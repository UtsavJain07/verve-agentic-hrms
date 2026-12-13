"""Reading a document's text in a separate process, within limits of time, CPU and memory.

The parsers (PDFium for PDF, the standard library for DOCX) run in a child process,
`python -I -m verve.modules.files.extract_child <kind>`, so a hostile file can crash, hang or
exhaust only that process. The child gets the bytes on stdin and answers one JSON object on
stdout, of at most 256 KiB; its stderr is discarded and its environment holds nothing but
`PATH`. It limits its own CPU time (and, on Linux, its address space) before parsing, and the
parent kills its whole process group when the wall clock runs out.

Whatever happens to the child is a result, never an error: the time limit is `timed_out`, and no
answer, a signal or a non-zero exit is `unreadable`. Only failing to start the child at all
raises, so the queue tries the job again later.
"""

import asyncio
import contextlib
import json
import os
import signal
import sys
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve.core.storage import FileKind
from verve.modules.files.limits import (
    EXTRACT_CPU_SECONDS,
    EXTRACT_MAX_CHARACTERS,
    EXTRACT_OUTPUT_MAX_BYTES,
    EXTRACT_WALL_SECONDS,
    KIB,
)

CHILD_MODULE: Final = "verve.modules.files.extract_child"
CHILD_ENVIRONMENT: Final = {"PATH": os.defpath}
# The kinds the child reads.
READABLE: Final = frozenset({FileKind.PDF, FileKind.DOCX})
# What a resume row holds: a reason of at most 200 characters, and pages in a smallint.
ERROR_MAX: Final = 200
PAGES_MAX: Final = 32_767
# The reasons of the two outcomes a seeded resume may also have.
NO_TEXT_REASON: Final = "The file has no text, such as a scan without a text layer."
LOCKED_REASON: Final = "The PDF is locked with a password."


class ExtractionStatus(StrEnum):
    """How reading a document ended: with its text, or why there is none."""

    PARSED = "parsed"
    EMPTY = "empty"
    ENCRYPTED = "encrypted"
    UNREADABLE = "unreadable"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True, slots=True)
class Extraction:
    """What reading a document gave.

    Attributes:
        status: How it ended.
        text: The text, only when `parsed`.
        truncated: Whether the text stops early: after 20 pages, or cut at 50,000 characters.
        pages: How many pages a PDF has; `None` for DOCX and when the file could not be opened.
        error: A short reason when there is no text, for the logs and support.
    """

    status: ExtractionStatus
    text: str | None = None
    truncated: bool = False
    pages: int | None = None
    error: str | None = None


async def extract_text(
    data: bytes, kind: FileKind, *, wall_seconds: float = EXTRACT_WALL_SECONDS
) -> Extraction:
    """Read the text of a PDF or DOCX file in a separate, limited process.

    Args:
        data: The file's bytes.
        kind: What the content is: PDF or DOCX.
        wall_seconds: How long the child may take before it is killed.

    Returns:
        The extraction; a file the child cannot read is a result, not an error.

    Raises:
        OSError: If the child process cannot be started.
    """
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-m",
        CHILD_MODULE,
        kind.value,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=CHILD_ENVIRONMENT,
        start_new_session=True,
    )
    try:
        async with asyncio.timeout(wall_seconds):
            output = await _exchange(process, data)
            if output is not None:
                await process.wait()
    except TimeoutError:
        return Extraction(
            ExtractionStatus.TIMED_OUT,
            error=f"Reading the file took longer than {wall_seconds:g} seconds.",
        )
    finally:
        await _stop(process)
    return _outcome(output, process.returncode)


def bounded(extraction: Extraction) -> Extraction:
    """Return the extraction within what a resume row holds, its status and text in step.

    Text exists exactly when the status is `parsed`, and only text is ever truncated; parsed
    text with nothing in it is `empty`. The text loses any NUL and is cut at 50,000 characters,
    a reason at 200, and the page count is kept between 0 and what the column holds.
    """
    pages = None if extraction.pages is None else min(max(extraction.pages, 0), PAGES_MAX)
    text = (extraction.text or "").replace("\x00", "")
    if extraction.status is ExtractionStatus.PARSED and text:
        return Extraction(
            ExtractionStatus.PARSED,
            text=text[:EXTRACT_MAX_CHARACTERS],
            truncated=extraction.truncated or len(text) > EXTRACT_MAX_CHARACTERS,
            pages=pages,
        )
    if extraction.status is ExtractionStatus.PARSED:
        return Extraction(ExtractionStatus.EMPTY, pages=pages, error=NO_TEXT_REASON)
    error = None if extraction.error is None else extraction.error[:ERROR_MAX]
    return Extraction(extraction.status, pages=pages, error=error)


def answer_of(output: bytes) -> Extraction | None:
    """Return the child's answer read from its output, or `None` if it is not one."""
    try:
        fields = json.loads(output)
        answer = Extraction(
            status=ExtractionStatus(fields["status"]),
            text=_optional(fields["text"], str),
            truncated=_required(fields["truncated"], bool),
            pages=_optional(fields["pages"], int),
            error=_optional(fields["error"], str),
        )
    # A recursion error comes from JSON nested deeper than the parser goes.
    except (KeyError, TypeError, ValueError, RecursionError):
        return None
    # Only the parent knows when time ran out.
    if answer.status is ExtractionStatus.TIMED_OUT:
        return None
    return answer


def _outcome(output: bytes | None, returncode: int | None) -> Extraction:
    """Turn the child's output and exit status into an extraction."""
    if output is None:
        return _unreadable(f"The reader answered more than {EXTRACT_OUTPUT_MAX_BYTES // KIB} KiB.")
    if returncode == -signal.SIGXCPU:
        return Extraction(
            ExtractionStatus.TIMED_OUT,
            error=f"Reading the file used more than {EXTRACT_CPU_SECONDS} seconds of CPU time.",
        )
    if returncode != 0:
        return _unreadable(f"The reader stopped without an answer (exit status {returncode}).")
    answer = answer_of(output)
    if answer is None:
        return _unreadable("The reader's answer could not be understood.")
    return bounded(answer)


async def _exchange(process: asyncio.subprocess.Process, data: bytes) -> bytes | None:
    """Send the file on stdin while reading stdout; `None` when the answer is too long."""
    stdin, stdout = process.stdin, process.stdout
    if stdin is None or stdout is None:
        raise RuntimeError("The reader was started without its pipes.")
    _, output = await asyncio.gather(
        _send(stdin, data), _read_at_most(stdout, EXTRACT_OUTPUT_MAX_BYTES)
    )
    return output


async def _send(stdin: asyncio.StreamWriter, data: bytes) -> None:
    """Write the file to the child and close its stdin; a child that stopped reading is fine."""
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


def _unreadable(reason: str) -> Extraction:
    return Extraction(ExtractionStatus.UNREADABLE, error=reason)


def _optional[T](value: object, kind: type[T]) -> T | None:
    """Return `value` if it is `None` or of `kind`; raise `TypeError` otherwise."""
    return None if value is None else _required(value, kind)


def _required[T](value: object, kind: type[T]) -> T:
    """Return `value` if it is of `kind`; raise `TypeError` otherwise.

    A bool is a number only to Python: `true` is no page count.
    """
    if not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool):
        raise TypeError(f"Expected {kind.__name__}, got {type(value).__name__}.")
    return value
