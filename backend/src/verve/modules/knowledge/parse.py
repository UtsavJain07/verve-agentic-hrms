"""Reading a policy's text and structure in a separate process, within limits.

`parse_document` runs `python -I -m verve.modules.knowledge.parse_child <kind>` through
`files.child.run_child`, so a hostile file can crash, hang or exhaust only that process: 30
seconds of wall clock and of CPU, 512 MiB of address space on Linux, an answer of at most 2 MiB.
The child reads PDF, DOCX, Markdown and plain text into blocks (headings, paragraphs, list items
and tables) and the canonical text: the blocks' texts joined by a blank line, each block's
offsets pointing into it. Passages, the viewer and citations all point into that text.

A file problem is a result, never an error: no text (`empty`), a locked PDF (`encrypted`), a
file that cannot be read or a reader that crashed (`unreadable`), or time running out
(`timed_out`), each with a reason a manager can act on. Only failing to start the child raises.

This module imports neither the database layer nor PDFium, since the child imports it too.
"""

import json
import signal
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve.core.storage import FileKind
from verve.modules.files.child import run_child
from verve.modules.knowledge.limits import (
    INGEST_ERROR_MAX_LENGTH,
    PARSE_CPU_SECONDS,
    PARSE_MAX_BLOCKS,
    PARSE_MAX_CHARACTERS,
    PARSE_MAX_PAGES,
    PARSE_OUTPUT_MAX_BYTES,
    PARSE_WALL_SECONDS,
)

CHILD_MODULE: Final = "verve.modules.knowledge.parse_child"
# The kinds a policy may be, all of which the child reads.
READABLE: Final = frozenset({FileKind.PDF, FileKind.DOCX, FileKind.MARKDOWN, FileKind.TEXT})
BLOCK_SEPARATOR: Final = "\n\n"
MAX_HEADING_LEVEL: Final = 6
PAGES_MAX: Final = 32_767
FIELDS_PER_BLOCK: Final = 5
NO_TEXT_REASON: Final = (
    "No text found: the file may be a scan, and text recognition is not supported."
)
LOCKED_REASON: Final = "The PDF is locked with a password."
TOO_LONG_REASON: Final = (
    f"The file is too long: at most {PARSE_MAX_PAGES} pages and {PARSE_MAX_CHARACTERS:,} "
    "characters are read. Split it into smaller documents."
)


class ParseStatus(StrEnum):
    """How reading a policy ended: with its text, or why there is none."""

    PARSED = "parsed"
    EMPTY = "empty"
    ENCRYPTED = "encrypted"
    UNREADABLE = "unreadable"
    TIMED_OUT = "timed_out"


class BlockKind(StrEnum):
    """What a block of a version's canonical text is."""

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"


@dataclass(frozen=True, slots=True)
class Block:
    """A heading, paragraph, list item or table of the canonical text: `text[start:end]`.

    Attributes:
        kind: What it is.
        level: A heading's level, from 1 (the outermost) to 6; 0 for other blocks.
        start: The offset of its first character.
        end: The offset after its last character.
        page: The page it starts on, from 1, for PDF files; `None` for other kinds.
    """

    kind: BlockKind
    level: int
    start: int
    end: int
    page: int | None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """What reading a policy gave.

    Attributes:
        status: How it ended.
        text: The canonical text, only when `parsed`.
        blocks: Its blocks, in order; one blank line separates each from the next.
        pages: How many pages a PDF has; `None` for other kinds and when it could not be opened.
        truncated: Whether reading stopped early, after 60 pages or 300,000 characters.
        error: Why there is no text, in words a manager can act on.
    """

    status: ParseStatus
    text: str | None = None
    blocks: tuple[Block, ...] = ()
    pages: int | None = None
    truncated: bool = False
    error: str | None = None


async def parse_document(
    data: bytes, kind: FileKind, *, wall_seconds: float = PARSE_WALL_SECONDS
) -> ParsedDocument:
    """Read a policy's canonical text and blocks in a separate, limited process.

    Args:
        data: The file's bytes.
        kind: What the content is: PDF, DOCX, Markdown or plain text.
        wall_seconds: How long the child may take before it is killed.

    Returns:
        The parsed document; a file the child cannot read is a result, not an error.

    Raises:
        OSError: If the child process cannot be started.
    """
    if kind not in READABLE:
        return _unreadable("Only PDF, DOCX, Markdown and plain text policies can be read.")
    outcome = await run_child(
        CHILD_MODULE,
        [kind.value],
        data,
        wall_seconds=wall_seconds,
        output_max_bytes=PARSE_OUTPUT_MAX_BYTES,
    )
    if outcome.timed_out:
        return ParsedDocument(
            ParseStatus.TIMED_OUT,
            error=f"Reading the file took longer than {wall_seconds:g} seconds.",
        )
    return _outcome(outcome.output, outcome.returncode)


def answer_of(output: bytes) -> ParsedDocument | None:
    """Return the child's answer read from its output, or `None` if it is not a valid one.

    Valid means: the fields have their types; the blocks, at most 20,000, tile the text of at most
    300,000 characters in order with one blank line between them; a heading's level is 1 to 6
    and any other block's 0; pages lie between 1 and the page count. Parsed text that is empty
    becomes `empty`, and a reason is cut to what a version row holds.
    """
    try:
        fields = json.loads(output)
        status = ParseStatus(fields["status"])
        text = _optional(fields["text"], str)
        pages = _optional(fields["pages"], int)
        truncated = _required(fields["truncated"], bool)
        error = _optional(fields["error"], str)
        raw_blocks = _required(fields["blocks"], list)
        blocks = tuple(_block(item) for item in raw_blocks[: PARSE_MAX_BLOCKS + 1])
    # A recursion error comes from JSON nested deeper than the parser goes.
    except (KeyError, TypeError, ValueError, RecursionError):
        return None
    # Only the parent knows when time ran out.
    if status is ParseStatus.TIMED_OUT or (pages is not None and not 0 <= pages <= PAGES_MAX):
        return None
    if status is not ParseStatus.PARSED:
        return ParsedDocument(status, pages=pages, error=_reason(error))
    if not text or not blocks:
        return ParsedDocument(ParseStatus.EMPTY, pages=pages, error=NO_TEXT_REASON)
    if not _tiles(text, blocks, pages):
        return None
    return ParsedDocument(ParseStatus.PARSED, text, blocks, pages, truncated)


def _outcome(output: bytes | None, returncode: int | None) -> ParsedDocument:
    """Turn the child's output and exit status into a parsed document."""
    if output is None:
        return _unreadable("The file's text is too large to read.")
    if returncode == -signal.SIGXCPU:
        return ParsedDocument(
            ParseStatus.TIMED_OUT,
            error=f"Reading the file used more than {PARSE_CPU_SECONDS} seconds of CPU time.",
        )
    if returncode != 0:
        return _unreadable(f"The reader stopped without an answer (exit status {returncode}).")
    answer = answer_of(output)
    if answer is None:
        return _unreadable("The reader's answer could not be understood.")
    return answer


def canonical_text(pieces: Sequence[str]) -> str:
    """Return the canonical text of blocks with these texts: joined by a blank line."""
    return BLOCK_SEPARATOR.join(pieces)


def _tiles(text: str, blocks: Sequence[Block], pages: int | None) -> bool:
    """Whether the blocks cover `text` in order, a blank line apart, with valid pages."""
    if len(text) > PARSE_MAX_CHARACTERS or len(blocks) > PARSE_MAX_BLOCKS or "\x00" in text:
        return False
    expected_start = 0
    for block in blocks:
        if block.start != expected_start or block.end <= block.start:
            return False
        if (block.kind is BlockKind.HEADING) != (block.level > 0):
            return False
        if block.page is not None and (pages is None or not 1 <= block.page <= pages):
            return False
        expected_start = block.end + len(BLOCK_SEPARATOR)
    if blocks[-1].end != len(text):
        return False
    separators = (text[block.end : block.end + len(BLOCK_SEPARATOR)] for block in blocks[:-1])
    return all(separator == BLOCK_SEPARATOR for separator in separators)


def _block(item: object) -> Block:
    """Return a block from its `[kind, level, start, end, page]` list; raise if it is not one."""
    fields = _required(item, list)
    if len(fields) != FIELDS_PER_BLOCK:
        raise ValueError("A block has five fields.")
    level = _required(fields[1], int)
    if not 0 <= level <= MAX_HEADING_LEVEL:
        raise ValueError("A heading's level is 1 to 6.")
    return Block(
        kind=BlockKind(_required(fields[0], str)),
        level=level,
        start=_required(fields[2], int),
        end=_required(fields[3], int),
        page=_optional(fields[4], int),
    )


def _reason(error: str | None) -> str:
    """Return a failure's reason within what a version row holds."""
    reason = (error or "The file could not be read.").replace("\x00", "").strip()
    return reason[:INGEST_ERROR_MAX_LENGTH] or "The file could not be read."


def _unreadable(reason: str) -> ParsedDocument:
    return ParsedDocument(ParseStatus.UNREADABLE, error=reason)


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
