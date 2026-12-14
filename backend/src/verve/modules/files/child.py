"""Running a parser in a separate process: bytes in on stdin, one bounded answer out on stdout.

A document from outside (a resume, a policy) is read by a child process, `python -I -m MODULE
ARGS...`, so a hostile file can crash, hang or exhaust only that process. The child gets the bytes
on stdin and writes its answer on stdout; its stderr is discarded, its environment holds nothing
but `PATH`, and it leads a process group of its own, which is killed when the wall clock runs out.
The child limits its own CPU time and memory before it parses anything.

Whatever happens to the child is an outcome for the caller to read, never an error: the time
running out, an answer that is too long, a signal or a non-zero exit. Only failing to start the
child at all raises.
"""

import asyncio
import contextlib
import os
import signal
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

CHILD_ENVIRONMENT: Final = {"PATH": os.defpath}


@dataclass(frozen=True, slots=True)
class ChildOutcome:
    """How a child process ended.

    Attributes:
        output: What it wrote on stdout; `None` when it wrote more than allowed, or ran out of
            time.
        returncode: Its exit status (negative: the signal that ended it); `None` when it ran out
            of time and was killed.
        timed_out: Whether the wall clock ran out before it answered and exited.
    """

    output: bytes | None
    returncode: int | None
    timed_out: bool = False


async def run_child(
    module: str,
    args: Sequence[str],
    data: bytes,
    *,
    wall_seconds: float,
    output_max_bytes: int,
) -> ChildOutcome:
    """Run `python -I -m module args...` on `data` and collect its answer.

    Args:
        module: The module the child runs, such as `verve.modules.files.extract_child`.
        args: The child's arguments.
        data: What the child reads on stdin.
        wall_seconds: How long the child may take before its process group is killed.
        output_max_bytes: The longest answer read; a longer one is dropped.

    Returns:
        The outcome: the answer and exit status, or that the time ran out.

    Raises:
        OSError: If the child process cannot be started.
    """
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-m",
        module,
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=CHILD_ENVIRONMENT,
        start_new_session=True,
    )
    try:
        async with asyncio.timeout(wall_seconds):
            output = await _exchange(process, data, output_max_bytes)
            if output is not None:
                await process.wait()
    except TimeoutError:
        return ChildOutcome(output=None, returncode=None, timed_out=True)
    finally:
        await _stop(process)
    return ChildOutcome(output=output, returncode=process.returncode)


async def _exchange(
    process: asyncio.subprocess.Process, data: bytes, output_max_bytes: int
) -> bytes | None:
    """Send the data on stdin while reading stdout; `None` when the answer is too long."""
    stdin, stdout = process.stdin, process.stdout
    if stdin is None or stdout is None:
        raise RuntimeError("The child was started without its pipes.")
    _, output = await asyncio.gather(_send(stdin, data), _read_at_most(stdout, output_max_bytes))
    return output


async def _send(stdin: asyncio.StreamWriter, data: bytes) -> None:
    """Write the data to the child and close its stdin; a child that stopped reading is fine."""
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        stdin.write(data)
        await stdin.drain()
    stdin.close()


async def _read_at_most(stream: asyncio.StreamReader, limit: int) -> bytes | None:
    """Read until the end of the stream; `None` as soon as more than `limit` bytes came."""
    output = bytearray()
    while chunk := await stream.read(limit + 1 - len(output)):
        output += chunk
        if len(output) > limit:
            return None
    return bytes(output)


async def _stop(process: asyncio.subprocess.Process) -> None:
    """Kill the child's process group unless it has ended, and wait for it."""
    if process.returncode is None:
        # The child leads its own session, so its group id is its pid.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    await process.wait()
