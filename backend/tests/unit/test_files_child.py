"""Running a child process: bytes in, a bounded answer out, and a wall clock it cannot outlive.

The child here is the standard library's `json.tool`, which reads JSON on stdin and writes it back,
so the tests need no parser of their own.
"""

import json
from pathlib import Path
from typing import Final

import pytest

from verve.modules.files import child
from verve.modules.files.child import ChildOutcome, run_child

ECHO: Final = "json.tool"
# Long enough to read, echo and exit; far too short to start Python at all.
STOPPED_AT_ONCE: Final = 0.001
ENOUGH: Final = 30.0


async def test_the_child_reads_the_data_and_its_answer_and_exit_status_come_back() -> None:
    outcome = await run_child(
        ECHO,
        ["--sort-keys", "--compact"],
        b'{"b": 1, "a": [true, null]}',
        wall_seconds=ENOUGH,
        output_max_bytes=1024,
    )

    assert outcome == ChildOutcome(output=b'{"a":[true,null],"b":1}\n', returncode=0)


async def test_a_large_input_and_answer_pass_both_ways_at_once() -> None:
    data = json.dumps({"text": "x" * 300_000}, separators=(",", ":")).encode()

    outcome = await run_child(
        ECHO, ["--compact"], data, wall_seconds=ENOUGH, output_max_bytes=len(data) + 1
    )

    assert outcome.returncode == 0
    assert outcome.output == data + b"\n"


async def test_an_answer_longer_than_allowed_is_dropped() -> None:
    data = json.dumps({"text": "x" * 5000}).encode()

    outcome = await run_child(ECHO, [], data, wall_seconds=ENOUGH, output_max_bytes=100)

    assert outcome.output is None
    assert not outcome.timed_out


async def test_a_child_that_fails_gives_its_exit_status_and_no_answer() -> None:
    outcome = await run_child(
        "verve.modules.files.no_such_child", [], b"", wall_seconds=ENOUGH, output_max_bytes=100
    )

    assert outcome == ChildOutcome(output=b"", returncode=1)


async def test_a_child_out_of_time_is_stopped() -> None:
    outcome = await run_child(ECHO, [], b"{}", wall_seconds=STOPPED_AT_ONCE, output_max_bytes=100)

    assert outcome == ChildOutcome(output=None, returncode=None, timed_out=True)


async def test_a_child_that_cannot_start_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(child.sys, "executable", str(tmp_path / "no-python-here"))

    with pytest.raises(OSError, match="no-python-here"):
        await run_child(ECHO, [], b"{}", wall_seconds=ENOUGH, output_max_bytes=100)
