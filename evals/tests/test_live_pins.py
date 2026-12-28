"""What a live run adds to a suite's run: the pinned, metered gateway and the report's pins."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pytest

from verve.ai.llm import Gateway
from verve.ai.llm.ledger import CallRecord, MemoryUsageSink, UsageSink
from verve.ai.llm.types import BudgetClass, CallContext, Purpose, Tier
from verve.ai.quality.reports import ResultRow
from verve.core.config import AppProfile, LlmMode, LlmSettings, RecordSource
from verve_eval.judge.grading import JudgeOutcome, judge_item
from verve_eval.judge.items import load_items
from verve_eval.live.hooks import (
    LiveHooks,
    OpenGate,
    current_hooks,
    item_gate,
    live_hooks,
    run_gateway,
    run_started_at,
)
from verve_eval.rag.runner import EvalSettings
from verve_eval.reports import RunHeader, RunRecord, count_metric, read_run, write_run

FIXTURE: Final = Path(__file__).parent / "fixtures" / "judge" / "labels_synthetic.jsonl"
CALL: Final = CallContext(purpose=Purpose.JUDGE, budget_class=BudgetClass.EVAL)
JUDGE_MODEL: Final = "qwen/qwen3.8-27b"
FAKE_MODEL: Final = "fake/extractive-v1"
STRONG_MODEL: Final = "openai/gpt-oss-120b"
STARTED: Final = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)
COMMIT: Final = "c" * 40


def gateway_settings(tmp_path: Path, mode: LlmMode = LlmMode.FAKE) -> LlmSettings:
    return EvalSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=date(2026, 10, 26),
        llm_cassette_dir=tmp_path / "cassettes",
    ).model_copy(
        update={
            "llm_mode": mode,
            "llm_record_source": RecordSource.FAKE,
            "llm_cassette_suite": "judge-dev",
        }
    )


class Keeping:
    """The live runner's wrapped sink, reduced to keeping what passes through it."""

    def __init__(self, inner: UsageSink) -> None:
        self.inner = inner
        self.calls: list[CallRecord] = []

    async def record(self, call: CallRecord) -> None:
        self.calls.append(call)
        await self.inner.record(call)

    async def chat_tokens(
        self, day: date, *, user_id: Any = None, interactive_only: bool = False
    ) -> int:
        return await self.inner.chat_tokens(day, user_id=user_id, interactive_only=interactive_only)


def judged(gateway: Gateway) -> JudgeOutcome:
    async def once() -> JudgeOutcome:
        try:
            return await judge_item(gateway, load_items("dev", FIXTURE)[0], call=CALL)
        finally:
            await gateway.aclose()

    return asyncio.run(once())


def test_inside_a_live_run_the_gateway_is_pinned_metered_and_kept(tmp_path: Path) -> None:
    wrapped: list[Keeping] = []

    def wrap(inner: UsageSink) -> UsageSink:
        wrapped.append(Keeping(inner))
        return wrapped[-1]

    hooks = LiveHooks(pins={Tier.JUDGE: JUDGE_MODEL}, wrap_sink=wrap)
    inner = MemoryUsageSink()
    with live_hooks(hooks):
        gateway = run_gateway(gateway_settings(tmp_path), sessions=None, sink=inner)
        outcome = judged(gateway)

    assert outcome.status == "judged"
    assert hooks.gateways == [gateway]
    ((sink,),) = (wrapped,)
    assert sink.inner is inner
    ((call,),) = (sink.calls,)
    # The fake answers under the pin, and the suite still reads its calls from its own sink.
    assert (call.tier, call.model) == (Tier.JUDGE, FAKE_MODEL)
    assert list(inner.calls) == [call]


def test_a_recording_live_run_writes_into_its_own_recordings(tmp_path: Path) -> None:
    hooks = LiveHooks(
        pins={Tier.JUDGE: JUDGE_MODEL}, wrap_sink=lambda inner: inner, cassette_suite="judge-weak"
    )
    with live_hooks(hooks):
        gateway = run_gateway(
            gateway_settings(tmp_path, LlmMode.RECORD), sessions=None, sink=MemoryUsageSink()
        )
        judged(gateway)

    written = sorted((tmp_path / "cassettes").rglob("*.json"))
    assert [path.relative_to(tmp_path / "cassettes").parts[:2] for path in written] == [
        ("judge-weak", "chat")
    ]


def test_a_pin_that_names_no_chat_model_fails_before_any_call(tmp_path: Path) -> None:
    hooks = LiveHooks(pins={Tier.FAST: "@cf/baai/bge-small-en-v1.5"}, wrap_sink=lambda s: s)

    with live_hooks(hooks), pytest.raises(ValueError, match="no chat model"):
        run_gateway(gateway_settings(tmp_path), sessions=None)
    assert hooks.gateways == []


def test_outside_a_live_run_nothing_is_pinned_gated_or_kept(tmp_path: Path) -> None:
    inner = MemoryUsageSink()
    before = datetime.now(UTC)

    outcome = judged(run_gateway(gateway_settings(tmp_path), sessions=None, sink=inner))

    assert current_hooks() is None
    assert isinstance(item_gate(), OpenGate)
    assert item_gate().finished() == {}
    assert before <= run_started_at() <= datetime.now(UTC) + timedelta(seconds=1)
    assert outcome.status == "judged"
    assert len(inner.calls) == 1


def test_a_live_run_keeps_its_first_start_and_its_gate() -> None:
    gate = OpenGate()
    hooks = LiveHooks(pins={}, wrap_sink=lambda s: s, gate=gate, started_at=STARTED)

    with live_hooks(hooks):
        assert run_started_at() == STARTED
        assert item_gate() is gate
    assert current_hooks() is None


def live_record() -> RunRecord:
    header = RunHeader(
        suite="text2sql",
        split="test",
        dataset_version=1,
        split_sha256="ab" * 32,
        items={"questions": 1},
        mode="live",
        day=STARTED.date(),
        code_tree="4b825dc642cb6eb9a060e54bf8d69288fbee4904",
        anchor=date(2026, 10, 26),
        sources={"live": 1},
        models=[
            {"tier": "strong", "model": STRONG_MODEL, "calls": 1, "tokens_in": 9, "tokens_out": 1}
        ],
    )
    row = ResultRow(
        item_id="text2sql-test-001",
        trial=0,
        category="questions",
        outcome="correct",
        passed=True,
        metrics={"correct": True},
        models=[STRONG_MODEL],
        failure=None,
    )
    return RunRecord(
        header=header,
        started_at=STARTED,
        finished_at=STARTED + timedelta(minutes=5),
        metrics=[count_metric("validator_escapes", 0, 1)],
        rows=[row],
        command="verve-eval live --suite text2sql --split test --headline --rev v0.10.0",
    )


def test_the_report_of_a_live_run_names_its_pins_and_the_headline_commit(
    tmp_path: Path,
) -> None:
    hooks = LiveHooks(
        pins={Tier.STRONG: STRONG_MODEL, Tier.JUDGE: JUDGE_MODEL},
        wrap_sink=lambda s: s,
        headline=True,
        code_commit=COMMIT,
    )

    with live_hooks(hooks):
        folder = write_run(live_record(), root=tmp_path)
    summary, _ = read_run(folder)

    assert summary.headline
    assert summary.provenance.code_commit == COMMIT
    ((use,),) = (summary.provenance.models,)
    assert (use.tier, use.model, use.pinned) == ("strong", STRONG_MODEL, True)


def test_outside_a_live_run_the_report_is_written_as_the_suite_built_it(tmp_path: Path) -> None:
    folder = write_run(live_record(), root=tmp_path)
    summary, _ = read_run(folder)

    assert not summary.headline
    assert summary.provenance.code_commit is None
    assert [use.pinned for use in summary.provenance.models] == [False]
