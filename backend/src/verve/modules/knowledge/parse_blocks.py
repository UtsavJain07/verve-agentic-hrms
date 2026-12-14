"""Building a policy's canonical text block by block, within the reading limits.

Each reader (PDF, DOCX, Markdown, text) hands its blocks to a `Collector` in document order. A
block's text is normalized as extracted text is (`extract_child.normalize`: line breaks, control
characters, NFC, spaces at line ends), blank lines inside it are made single line breaks, and a
heading becomes one line; a block left empty is dropped. The canonical text is the blocks joined
by one blank line, so it is normalized too, and each block knows its offsets in it.

Collecting stops at 300,000 characters or 20,000 blocks; the result is then `truncated`.
"""

import re
from typing import Final

from verve.modules.files.extract_child import normalize
from verve.modules.knowledge.limits import PARSE_MAX_BLOCKS, PARSE_MAX_CHARACTERS
from verve.modules.knowledge.parse import (
    BLOCK_SEPARATOR,
    MAX_HEADING_LEVEL,
    NO_TEXT_REASON,
    Block,
    BlockKind,
    ParsedDocument,
    ParseStatus,
    canonical_text,
)

BLANK_LINES: Final = re.compile(r"\n{2,}")
WHITESPACE: Final = re.compile(r"\s+")


class Collector:
    """Collects blocks into the canonical text, up to the limits.

    Attributes:
        truncated: Whether a block was left out because a limit was reached.
    """

    def __init__(self) -> None:
        self._pieces: list[str] = []
        self._blocks: list[Block] = []
        self._size = 0
        self.truncated = False

    @property
    def full(self) -> bool:
        """Whether a limit was reached, so further blocks are left out."""
        return self.truncated

    def add(self, kind: BlockKind, text: str, *, level: int = 0, page: int | None = None) -> None:
        """Add a block, unless its text is empty once normalized or a limit was reached.

        Args:
            kind: What it is.
            text: Its text as read.
            level: A heading's level, kept between 1 and 6; ignored for other blocks.
            page: The page it starts on, for PDF files.
        """
        if self.truncated:
            return
        piece = clean(text, heading=kind is BlockKind.HEADING)
        if not piece:
            return
        start = self._size + (len(BLOCK_SEPARATOR) if self._pieces else 0)
        end = start + len(piece)
        if end > PARSE_MAX_CHARACTERS or len(self._blocks) >= PARSE_MAX_BLOCKS:
            self.truncated = True
            return
        heading_level = min(max(level, 1), MAX_HEADING_LEVEL) if kind is BlockKind.HEADING else 0
        self._pieces.append(piece)
        self._blocks.append(Block(kind, heading_level, start, end, page))
        self._size = end

    def result(self, *, pages: int | None = None, truncated: bool = False) -> ParsedDocument:
        """Return the parsed document; `empty` when no block has text.

        Args:
            pages: How many pages the file has, for PDF files.
            truncated: Whether the reader itself stopped early, such as after 60 pages.
        """
        if not self._pieces:
            return ParsedDocument(ParseStatus.EMPTY, pages=pages, error=NO_TEXT_REASON)
        return ParsedDocument(
            ParseStatus.PARSED,
            text=canonical_text(self._pieces),
            blocks=tuple(self._blocks),
            pages=pages,
            truncated=truncated or self.truncated,
        )


def clean(text: str, *, heading: bool = False) -> str:
    """Return a block's text normalized, with single line breaks; a heading on one line."""
    normalized = normalize(text)
    if heading:
        return WHITESPACE.sub(" ", normalized)
    return BLANK_LINES.sub("\n", normalized)
