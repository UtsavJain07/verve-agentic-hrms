"""The live runner's day ledger, its budget checks and its minute pacing."""

import json
import threading
from datetime import UTC, date, datetime
from pathlib import Path

from verve_eval.live.ledger import (
    Budget,
    DayLedger,
    Estimate,
    MinuteWindow,
    ModelLimits,
    ModelUsage,
    ledger_path,
    lock_path,
    locked,
    next_midnight,
)

MODEL = "openai/gpt-oss-20b"
FREE = ModelLimits(rpm=10, rpd=100, tpm=8000, tpd=200_000)
NOW = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
ITEM = Estimate(requests=2, tokens=5000)


def budget(**changes: int) -> Budget:
    return Budget(share=0.5, limits={MODEL: FREE}, **changes)


def test_the_ledger_is_one_file_per_utc_day(tmp_path: Path) -> None:
    assert ledger_path(tmp_path, date(2026, 12, 25)) == tmp_path / "usage-2026-12-25.json"


def test_the_ledger_is_replaced_after_every_call_and_read_back(tmp_path: Path) -> None:
    path = ledger_path(tmp_path, date(2026, 12, 25))
    ledger = DayLedger(path)

    ledger.add(MODEL, input_tokens=900, output_tokens=100)
    ledger.add(MODEL, input_tokens=800, output_tokens=50)

    assert json.loads(path.read_text(encoding="utf-8")) == {
        MODEL: {"requests": 2, "input_tokens": 1700, "output_tokens": 150}
    }
    assert DayLedger(path).usage(MODEL) == ModelUsage(
        requests=2, input_tokens=1700, output_tokens=150
    )
    # No temporary file is left: only the ledger and its lock file.
    assert sorted(entry.name for entry in tmp_path.iterdir()) == sorted(
        [path.name, lock_path(path).name]
    )


def test_two_runs_on_one_day_share_the_ledger(tmp_path: Path) -> None:
    path = ledger_path(tmp_path, date(2026, 12, 25))
    DayLedger(path).add(MODEL, input_tokens=10, output_tokens=0)
    DayLedger(path).add(MODEL, input_tokens=10, output_tokens=0)

    assert DayLedger(path).usage(MODEL).requests == 2


def test_two_runs_that_read_before_either_writes_lose_nothing(tmp_path: Path) -> None:
    path = ledger_path(tmp_path, date(2026, 12, 25))
    first, second = DayLedger(path), DayLedger(path)

    first.add(MODEL, input_tokens=100, output_tokens=0)
    second.add(MODEL, input_tokens=100, output_tokens=0)

    assert DayLedger(path).usage(MODEL) == ModelUsage(requests=2, input_tokens=200)


def test_a_run_waits_for_the_lock_before_it_reads_adds_and_replaces(tmp_path: Path) -> None:
    path = ledger_path(tmp_path, date(2026, 12, 25))
    writer = threading.Thread(
        target=lambda: DayLedger(path).add(MODEL, input_tokens=10, output_tokens=0)
    )

    with locked(path):
        writer.start()
        writer.join(timeout=0.3)
        waiting = writer.is_alive()
        written_meanwhile = path.exists()
    writer.join(timeout=10)

    assert waiting
    assert not written_meanwhile
    assert DayLedger(path).usage(MODEL).requests == 1


def test_an_item_within_every_share_may_start() -> None:
    assert (
        budget().check(
            MODEL, ITEM, today=ModelUsage(), run=ModelUsage(), requests_left_today=100, now=NOW
        )
        is None
    )


def test_the_run_stops_at_its_share_of_the_day_requests() -> None:
    today = ModelUsage(requests=49)

    stop = budget().check(MODEL, ITEM, today=today, run=today, requests_left_today=None, now=NOW)

    assert stop is not None
    assert stop.reason == "daily_share"
    assert stop.resumes_at == datetime(2026, 12, 26, tzinfo=UTC)


def test_the_run_stops_at_its_share_of_the_day_tokens() -> None:
    today = ModelUsage(requests=1, input_tokens=96_000)

    stop = budget().check(MODEL, ITEM, today=today, run=today, requests_left_today=None, now=NOW)

    assert stop is not None
    assert stop.reason == "daily_share"
    assert "tokens" in stop.detail


def test_the_header_count_keeps_the_owner_half() -> None:
    # The owner used 40 requests today with the same key: 60 left, and 60 - 2 > 50 still holds.
    fine = budget().check(
        MODEL, ITEM, today=ModelUsage(), run=ModelUsage(), requests_left_today=60, now=NOW
    )
    # At 51 left, the item's 2 would eat into the owner's 50.
    stop = budget().check(
        MODEL, ITEM, today=ModelUsage(), run=ModelUsage(), requests_left_today=51, now=NOW
    )

    assert fine is None
    assert stop is not None
    assert stop.reason == "daily_share"
    assert "left today" in stop.detail


def test_the_run_caps_count_per_model() -> None:
    run = ModelUsage(requests=9)

    stop = budget(max_requests=10).check(
        MODEL, ITEM, today=run, run=run, requests_left_today=None, now=NOW
    )
    tokens = budget(max_tokens=4000).check(
        MODEL, ITEM, today=ModelUsage(), run=ModelUsage(), requests_left_today=None, now=NOW
    )

    assert stop is not None
    assert stop.reason == "run_cap"
    assert stop.resumes_at is None
    assert tokens is not None
    assert tokens.reason == "run_cap"


def test_next_midnight_is_utc() -> None:
    assert next_midnight(datetime(2026, 12, 31, 23, 59, tzinfo=UTC)) == datetime(
        2027, 1, 1, tzinfo=UTC
    )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_pacing_waits_until_the_minute_window_has_room() -> None:
    clock = Clock()
    window = MinuteWindow(5, 4000, clock)
    for _ in range(4):
        window.add(500)
        clock.now += 5

    # 4 calls in the window; an item of 2 requests needs the oldest gone: 60 s after it.
    assert window.wait_for(Estimate(requests=2, tokens=500)) == 40.0
    assert window.wait_for(Estimate(requests=1, tokens=500)) == 0.0


def test_pacing_counts_tokens_too() -> None:
    clock = Clock()
    window = MinuteWindow(None, 4000, clock)
    window.add(3500)
    clock.now += 10

    assert window.wait_for(Estimate(requests=1, tokens=1000)) == 50.0


def test_an_empty_window_always_admits_the_next_item() -> None:
    window = MinuteWindow(5, 4000, Clock())

    assert window.wait_for(Estimate(requests=8, tokens=25_000)) == 0.0
