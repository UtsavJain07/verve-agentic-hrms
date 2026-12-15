"""Leases, the queue's expected waits, process names and what runs spend.

A process names itself `api:<host>:<pid>:<boot>`, new at every start, and holds each run it
executes by a lease 30 seconds ahead, renewed every 10. A queued run is told its place and how
long it may wait: its place times a run's usual active time, shared over the slots. A run's spend
adds up its steps' model calls over every segment, by purpose too.
"""

import re
from datetime import timedelta
from typing import Final

import pytest

from verve.ai.copilot import runs
from verve.ai.copilot.runs import Spend, owner_id_for, wait_seconds
from verve.ai.copilot.runtime.base import ModelCall, StepRecord
from verve.ai.llm.types import Purpose

OWNER: Final = re.compile(r"^api:[^:]{1,64}:\d+:[0-9a-f]{8}$")


def test_a_lease_outlives_two_missed_heartbeats() -> None:
    lease, heartbeat = runs.LEASE, runs.HEARTBEAT
    assert (lease, heartbeat) == (timedelta(seconds=30), timedelta(seconds=10))
    assert lease > 2 * heartbeat
    assert lease.total_seconds() > runs.RECOVERY_SECONDS


@pytest.mark.parametrize(
    ("position", "median_ms", "slots", "wait"),
    [
        (1, None, 2, 5),  # fewer than 5 finished runs: 10 seconds each
        (2, None, 2, 10),
        (3, None, 1, 30),
        (1, 4_000.0, 2, 2),
        (3, 4_000.0, 2, 6),
        (1, 1_500.0, 4, 1),  # never less than a second while waiting
        (5, 12_345.0, 3, 21),
        (1, None, 0, 10),  # no slots counts as one
    ],
)
def test_the_wait_is_the_place_times_a_runs_time_over_the_slots(
    position: int, median_ms: float | None, slots: int, wait: int
) -> None:
    assert wait_seconds(position, median_ms, slots) == wait


def test_a_process_is_named_anew_at_every_start() -> None:
    first = owner_id_for("api-7f9c", 41)
    second = owner_id_for("api-7f9c", 41)
    named = owner_id_for("h" * 100, 7, boot="0a1b2c3d")

    assert OWNER.match(first)
    assert first != second
    assert first.rsplit(":", 1)[0] == "api:api-7f9c:41"
    assert named == f"api:{'h' * 64}:7:0a1b2c3d"


def test_spend_adds_up_every_steps_calls_by_purpose() -> None:
    spend = Spend.of(
        {
            "calls": 1,
            "tokens_in": 100,
            "tokens_out": 10,
            "by_purpose": {"route": {"calls": 1, "tokens": 110}},
        }
    )
    step = StepRecord()
    step.calls.extend([call(Purpose.SPECIALIST, 300, 40), call(Purpose.ROUTE, 90, 12)])

    spend.add(step)

    assert spend.as_json() == {
        "calls": 3,
        "tokens_in": 490,
        "tokens_out": 62,
        "by_purpose": {
            "route": {"calls": 2, "tokens": 212},
            "specialist": {"calls": 1, "tokens": 340},
        },
    }


def test_a_run_that_spent_nothing_reads_as_zero() -> None:
    spend = Spend.of({})

    spend.add(StepRecord())

    assert spend.as_json() == {"calls": 0, "tokens_in": 0, "tokens_out": 0, "by_purpose": {}}


def call(purpose: Purpose, tokens_in: int, tokens_out: int) -> ModelCall:
    return ModelCall(
        purpose=purpose,
        model="fake/model",
        prompt_id=f"copilot.{purpose.value}",
        prompt_version=1,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        ms=3,
    )
