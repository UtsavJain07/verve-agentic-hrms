"""The process that reads a policy: `python -I -m verve.modules.knowledge.parse_child KIND`.

`parse.parse_document` starts it with the file's bytes on stdin and reads one JSON object from
its stdout: `status` (`parsed`, `empty`, `encrypted` or `unreadable`), `text` (the canonical
text), `blocks` (each `[kind, level, start, end, page]`), `pages`, `truncated` and `error`. Before
it reads anything the process limits its own CPU time to 30 seconds and, on Linux, its address
space to 512 MiB, so a file that makes a reader spin or allocate without end stops here; a crash
only ends this process, which the parent reads as `unreadable`.

The readers: `parse_pdf` (PDFium), `parse_docx` (the standard library) and `parse_markdown`
(Markdown and plain text, read as UTF-8).
"""

import json
import resource
import sys
from collections.abc import Sequence
from typing import Any, Final

from verve.core.storage import FileKind
from verve.modules.files.limits import PLATFORM_MAX_BYTES
from verve.modules.knowledge.limits import PARSE_ADDRESS_SPACE_BYTES, PARSE_CPU_SECONDS
from verve.modules.knowledge.parse import READABLE, ParsedDocument, ParseStatus
from verve.modules.knowledge.parse_docx import read_docx
from verve.modules.knowledge.parse_markdown import read_markdown, read_text
from verve.modules.knowledge.parse_pdf import read_pdf

BYTE_ORDER_MARK: Final = "﻿"


def main(arguments: Sequence[str]) -> int:
    """Read a policy on stdin and write its blocks and canonical text on stdout.

    Args:
        arguments: The command's arguments: the kind's MIME type.

    Returns:
        The exit status: 0 whenever an answer was written.
    """
    limit_resources()
    data = sys.stdin.buffer.read(PLATFORM_MAX_BYTES + 1)
    kind = _kind(arguments)
    if kind is None:
        parsed = ParsedDocument(ParseStatus.UNREADABLE, error="Unknown kind of file.")
    else:
        parsed = parse(data, kind)
    answer = json.dumps(_answer(parsed), ensure_ascii=False, separators=(",", ":"))
    sys.stdout.buffer.write(answer.encode())
    sys.stdout.buffer.flush()
    return 0


def limit_resources(platform: str = sys.platform) -> None:
    """Limit this process's CPU time and, on Linux, its address space.

    Args:
        platform: The operating system, as `sys.platform` names it; macOS does not enforce a
            limit on the address space, so there it is not set.
    """
    _lower(resource.RLIMIT_CPU, PARSE_CPU_SECONDS)
    if platform == "linux":
        _lower(resource.RLIMIT_AS, PARSE_ADDRESS_SPACE_BYTES)


def parse(data: bytes, kind: FileKind) -> ParsedDocument:
    """Read a policy of `kind` in this process; see the readers' descriptions."""
    if kind is FileKind.PDF:
        return read_pdf(data)
    if kind is FileKind.DOCX:
        return read_docx(data)
    text = data.decode("utf-8", errors="replace").removeprefix(BYTE_ORDER_MARK)
    return read_markdown(text) if kind is FileKind.MARKDOWN else read_text(text)


def _answer(parsed: ParsedDocument) -> dict[str, Any]:
    """Return the answer's fields, each block as a compact list."""
    return {
        "status": parsed.status.value,
        "text": parsed.text,
        "blocks": [
            [block.kind.value, block.level, block.start, block.end, block.page]
            for block in parsed.blocks
        ],
        "pages": parsed.pages,
        "truncated": parsed.truncated,
        "error": parsed.error,
    }


def _kind(arguments: Sequence[str]) -> FileKind | None:
    """Return the kind the only argument names, when the child reads that kind."""
    named = {kind.value: kind for kind in READABLE}
    return named.get(arguments[0]) if len(arguments) == 1 else None


def _lower(limit: int, value: int) -> None:
    """Set a resource limit, soft and hard, to `value` or the hard limit already in place."""
    _, hard = resource.getrlimit(limit)
    if hard != resource.RLIM_INFINITY:
        value = min(value, hard)
    resource.setrlimit(limit, (value, value))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
