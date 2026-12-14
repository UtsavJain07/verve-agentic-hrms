"""The application clock, the real-time ticker and the anchor file."""

import asyncio
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from testkit.timing import budget
from verve.core.clock import (
    COMPANY_TZ,
    UNIX_EPOCH,
    FrozenClock,
    SystemClock,
    SystemTicker,
    Ticker,
    clock_from_settings,
    load_anchor_date,
    unix_ms,
)
from verve.core.config import AppProfile, Settings

ANCHOR = date(2026, 10, 26)
START = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
ANCHOR_FILE = Path(__file__).resolve().parents[3] / "evals" / "anchor.yaml"


def test_frozen_clock_starts_at_ten_in_the_morning_company_time() -> None:
    clock = FrozenClock(ANCHOR)

    first = clock.now()

    assert first == START
    assert first.tzinfo is UTC
    assert first.astimezone(COMPANY_TZ).hour == 10


def test_each_reading_moves_the_frozen_clock_by_one_step() -> None:
    clock = FrozenClock(ANCHOR, step=timedelta(seconds=2))

    readings = [clock.now() for _ in range(3)]

    assert readings == [START, START + timedelta(seconds=2), START + timedelta(seconds=4)]


def test_today_does_not_move_the_frozen_clock() -> None:
    clock = FrozenClock(ANCHOR)

    assert clock.today() == ANCHOR
    assert clock.today() == ANCHOR
    assert clock.now() == START


def test_today_follows_the_company_time_zone() -> None:
    clock = FrozenClock(ANCHOR)

    # 18:30 UTC is midnight in India.
    clock.advance(timedelta(hours=13, minutes=59, seconds=59))
    assert clock.today() == ANCHOR
    clock.advance(timedelta(seconds=1))
    assert clock.today() == date(2026, 10, 27)


def test_advance_moves_the_frozen_clock_forward() -> None:
    clock = FrozenClock(ANCHOR)

    clock.advance(timedelta(days=7))

    assert clock.now() == START + timedelta(days=7)


def test_frozen_clock_never_moves_back() -> None:
    clock = FrozenClock(ANCHOR)

    with pytest.raises(ValueError, match="only moves forward"):
        clock.advance(timedelta(microseconds=-1))


@pytest.mark.parametrize("step", [timedelta(0), timedelta(milliseconds=-1)])
def test_frozen_clock_step_must_be_positive(step: timedelta) -> None:
    with pytest.raises(ValueError, match="step must be positive"):
        FrozenClock(ANCHOR, step=step)


def test_system_clock_reads_real_time() -> None:
    clock = SystemClock()

    before = datetime.now(UTC)
    now = clock.now()
    after = datetime.now(UTC)
    today = clock.today()

    assert before <= now <= after
    assert now.tzinfo is UTC
    assert today in {before.astimezone(COMPANY_TZ).date(), after.astimezone(COMPANY_TZ).date()}


def test_the_system_ticker_reads_real_time_whatever_the_business_date() -> None:
    ticker: Ticker = SystemTicker()

    first, second = ticker.monotonic(), ticker.monotonic()
    before = datetime.now(UTC).date()
    day = ticker.utc_day()
    after = datetime.now(UTC).date()

    assert second >= first
    assert abs(first - time.monotonic()) < 60
    assert day in {before, after}


async def test_the_system_ticker_sleeps_real_seconds_and_never_a_negative_wait() -> None:
    ticker = SystemTicker()
    started = time.monotonic()

    await ticker.sleep(0.02)
    await ticker.sleep(-5)
    await asyncio.wait_for(ticker.sleep(0), timeout=budget(1.0))

    assert time.monotonic() - started >= 0.02


def test_unix_ms() -> None:
    assert unix_ms(UNIX_EPOCH) == 0
    assert unix_ms(START) == 1_792_989_000_000
    assert unix_ms(UNIX_EPOCH + timedelta(microseconds=1999)) == 1


def test_clock_from_settings_freezes_time_in_tests() -> None:
    settings = Settings(_env_file=None, app_profile=AppProfile.TEST, app_anchor_date=ANCHOR)

    clock = clock_from_settings(settings)

    assert isinstance(clock, FrozenClock)
    assert clock.now() == START


def test_clock_from_settings_uses_real_time_in_dev() -> None:
    clock = clock_from_settings(Settings(_env_file=None, app_anchor_date=ANCHOR))

    assert isinstance(clock, SystemClock)


def test_the_anchor_file_sets_a_monday() -> None:
    anchor = load_anchor_date(ANCHOR_FILE)

    assert anchor == ANCHOR
    assert anchor.weekday() == 0


@pytest.mark.parametrize("content", ["anchor_date: 2026-10-26\n", "anchor_date: '2026-10-26'\n"])
def test_load_anchor_date_accepts_dates_and_iso_strings(content: str, tmp_path: Path) -> None:
    path = tmp_path / "anchor.yaml"
    path.write_text(content, encoding="utf-8")

    assert load_anchor_date(path) == ANCHOR


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("anchor_date: 2026-10-26 10:00:00\n", "must set anchor_date"),
        ("anchor_date: 26\n", "must set anchor_date"),
        ("other: 2026-10-26\n", "must set anchor_date"),
        ("- 2026-10-26\n", "must set anchor_date"),
        ("anchor_date: [unclosed\n", "not valid YAML"),
        ("anchor_date: 26/10/2026\n", "Invalid isoformat"),
    ],
)
def test_load_anchor_date_rejects_anything_else(content: str, message: str, tmp_path: Path) -> None:
    path = tmp_path / "anchor.yaml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_anchor_date(path)
