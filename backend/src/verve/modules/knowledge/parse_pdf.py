"""Reading a PDF policy into blocks with PDFium, from each line's text, font size and position.

PDFium gives the text of a page line by line. For each line the reader keeps its text, the font
size of its first character (`FPDFText_GetFontSize`) and where that character stands
(`FPDFText_GetCharOrigin`). Then, over the first 60 pages:

1. Lines repeated at the same height at the top or bottom of at least half the pages (two lines at
   each edge, digits ignored), smaller than a heading, are running heads, footers and page
   numbers, and are dropped.
2. The body size is the median font size, weighted by characters. A line of at most 120
   characters with a letter and without a closing full stop is a heading when its size is at
   least 1.15 times the body size (level 1 for the largest such size, then 2, then 3), or when it
   stands on its own and starts with a section number (`2 Scope`, `2.3 Carry forward`, `Section
   4 Pay`, the level counting the number's parts).
3. A line starting with a bullet (`•`, `-`, `*` or an en dash) starts a list item (the bullet
   dropped), and one starting with `n.` or `n)` a numbered one (the number kept); the item goes
   on over the lines indented past its marker.
4. Other lines join into paragraphs. A vertical gap of more than 1.5 times the usual distance
   between lines ends a paragraph; so does a new page, unless the paragraph had not ended a
   sentence and the next line goes on in lower case. A hyphen at a line's end before a lower-case
   letter joins the word. PDFium joins most such words itself, giving the two lines as one; the
   gap after that line is measured from its last character's baseline.

PDF text has no cells, so a PDF has no table blocks. A password (or a security handler PDFium
does not know) is `encrypted`; any other load error `unreadable`.
"""

import ctypes
import math
import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, Final

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pypdfium2.raw as pdfium_c  # type: ignore[import-untyped]

from verve.modules.knowledge.limits import PARSE_MAX_CHARACTERS, PARSE_MAX_PAGES
from verve.modules.knowledge.parse import (
    LOCKED_REASON,
    BlockKind,
    ParsedDocument,
    ParseStatus,
)
from verve.modules.knowledge.parse_blocks import Collector

LOCKED: Final = frozenset({pdfium_c.FPDF_ERR_PASSWORD, pdfium_c.FPDF_ERR_SECURITY})
DAMAGED_REASON: Final = "The PDF is damaged or not a PDF, and cannot be opened."
UNREADABLE_PAGE_REASON: Final = "A page of the PDF is damaged and cannot be read."
LINE_BREAKS: Final = frozenset({10, 13})
# PDFium's mark where it joined a word hyphenated at a line's end: the word goes on, unbroken.
JOINED_HYPHEN: Final = 2
UNICODE_MAX: Final = 0x10FFFF
SURROGATES: Final = range(0xD800, 0xE000)
# Text is collected up to this many characters, which the canonical text then cuts.
RAW_CHARACTERS_MAX: Final = 2 * PARSE_MAX_CHARACTERS
SIZE_DIGITS: Final = 1
HEADING_SIZE_RATIO: Final = 1.15
HEADING_MAX_CHARACTERS: Final = 120
MAX_SIZE_LEVELS: Final = 3
PARAGRAPH_GAP_RATIO: Final = 1.5
EDGE_LINES: Final = 2
RUNNING_SHARE: Final = 0.5
MIN_RUNNING_PAGES: Final = 2
INDENT_TOLERANCE: Final = 1.0
BULLET: Final = re.compile(r"[\u2022\-*\u2013][ \t]+(\S.*)")
NUMBERED_ITEM: Final = re.compile(r"\d{1,3}[.)][ \t]+\S")
NUMBERED_HEADING: Final = re.compile(
    r"(?:(\d+(?:\.\d+)+)\.?|\d+|Section[ \t]+(\d+(?:\.\d+)*)\.?)[ \t]+([^\W\d_])"
)
DIGITS: Final = re.compile(r"\d+")
SENTENCE_ENDS: Final = (".", "?", "!", ":")


@dataclass(frozen=True, slots=True)
class _Line:
    """A line of a page.

    Attributes:
        text: Its text, without the spaces around it.
        size: The font size of its first character, in points.
        x: Where its first character starts, from the page's left edge.
        y: Its baseline, from the page's bottom edge.
        page: Its page, from 1.
        bottom: The baseline of its last character: lower than `y` when PDFium joined a word
            hyphenated at the line's end, and the line goes on on the next one.
    """

    text: str
    size: float
    x: float
    y: float
    page: int
    bottom: float


@dataclass(slots=True)
class _Open:
    """The paragraph or list item being read."""

    kind: BlockKind
    text: str
    page: int
    marker_x: float


def read_pdf(data: bytes) -> ParsedDocument:
    """Read a PDF's blocks from its first 60 pages; see the module's description."""
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if exc.err_code in LOCKED:
            return ParsedDocument(ParseStatus.ENCRYPTED, error=LOCKED_REASON)
        return ParsedDocument(ParseStatus.UNREADABLE, error=DAMAGED_REASON)
    try:
        pages: int = len(document)
        page_lines, complete = _pages(document, min(pages, PARSE_MAX_PAGES))
    except pdfium.PdfiumError:
        return ParsedDocument(ParseStatus.UNREADABLE, error=UNREADABLE_PAGE_REASON)
    finally:
        document.close()
    blocks = Collector()
    _Layout(_without_running_lines(page_lines)).add_to(blocks)
    return blocks.result(pages=pages, truncated=pages > PARSE_MAX_PAGES or not complete)


def _pages(document: Any, count: int) -> tuple[list[list[_Line]], bool]:
    """Return the lines of the first `count` pages, and whether all their text was read."""
    pages: list[list[_Line]] = []
    budget = RAW_CHARACTERS_MAX
    for index in range(count):
        page = document[index]
        try:
            textpage = page.get_textpage()
            try:
                lines, used = _lines(textpage.raw, index + 1, budget)
            finally:
                textpage.close()
        finally:
            page.close()
        pages.append(lines)
        budget -= used
        if budget <= 0:
            return pages, False
    return pages, True


def _lines(handle: Any, page: int, budget: int) -> tuple[list[_Line], int]:
    """Return a text page's lines, reading at most `budget` characters, and how many it read."""
    count = min(pdfium_c.FPDFText_CountChars(handle), budget)
    lines: list[_Line] = []
    characters: list[str] = []
    first = last = -1
    for index in range(max(count, 0)):
        code = pdfium_c.FPDFText_GetUnicode(handle, index)
        if code in LINE_BREAKS:
            _close_line(handle, page, characters, (first, last), lines)
            characters, first, last = [], -1, -1
            continue
        character = _character(code)
        if character.strip():
            first = index if first < 0 else first
            last = index
        characters.append(character)
    _close_line(handle, page, characters, (first, last), lines)
    return lines, max(count, 0)


def _character(code: int) -> str:
    """Return the character PDFium gives as `code`; nothing for a mark or an invalid code."""
    if code in {0, JOINED_HYPHEN} or code in SURROGATES or code > UNICODE_MAX:
        return ""
    return chr(code)


def _close_line(
    handle: Any,
    page: int,
    characters: Sequence[str],
    visible: tuple[int, int],
    lines: list[_Line],
) -> None:
    """Add the line of `characters` to `lines`, unless it has nothing visible.

    `visible` holds the indexes of its first and last visible characters, or -1.
    """
    first, last = visible
    if first < 0:
        return
    x, y = _origin(handle, first)
    size = round(float(pdfium_c.FPDFText_GetFontSize(handle, first)), SIZE_DIGITS)
    _, bottom = _origin(handle, last)
    lines.append(_Line("".join(characters).strip(), size, x, y, page, min(y, bottom)))


def _origin(handle: Any, index: int) -> tuple[float, float]:
    """Return where a character stands on its page: its origin's x and y."""
    x = ctypes.c_double()
    y = ctypes.c_double()
    pdfium_c.FPDFText_GetCharOrigin(handle, index, ctypes.byref(x), ctypes.byref(y))
    return x.value, y.value


def _without_running_lines(pages: Sequence[Sequence[_Line]]) -> list[_Line]:
    """Return the lines of all pages without running heads, footers and page numbers.

    A line in a heading's size is never one: numbered headings that often open a page
    (`3. Scope`, `4. Pay`) look alike once their digits are ignored.
    """
    every = [line for lines in pages for line in lines]
    if len(pages) < MIN_RUNNING_PAGES:
        return every
    largest = HEADING_SIZE_RATIO * _body_size(every)
    seen: Counter[tuple[str, int]] = Counter()
    for lines in pages:
        seen.update(
            {
                _running_key(lines[index])
                for index in _edges(len(lines))
                if lines[index].size < largest
            }
        )
    threshold = max(MIN_RUNNING_PAGES, math.ceil(len(pages) * RUNNING_SHARE))
    running = {key for key, count in seen.items() if count >= threshold}
    kept: list[_Line] = []
    for lines in pages:
        edges = _edges(len(lines))
        kept.extend(
            line
            for index, line in enumerate(lines)
            if index not in edges or line.size >= largest or _running_key(line) not in running
        )
    return kept


def _edges(count: int) -> set[int]:
    """Return the indexes of a page's first and last two lines."""
    return {*range(min(EDGE_LINES, count)), *range(max(count - EDGE_LINES, 0), count)}


def _running_key(line: _Line) -> tuple[str, int]:
    """Return a line as running lines repeat it: at the same height, its digits as `#`."""
    return DIGITS.sub("#", " ".join(line.text.split())).lower(), round(line.y)


class _Layout:
    """Turns a document's lines into blocks; see the module's description."""

    def __init__(self, lines: Sequence[_Line]) -> None:
        self._lines = lines
        body = _body_size(lines)
        sizes = sorted(
            {
                line.size
                for line in lines
                if _could_head(line.text) and line.size >= HEADING_SIZE_RATIO * body
            },
            reverse=True,
        )
        self._size_levels = {size: min(rank, MAX_SIZE_LEVELS) for rank, size in enumerate(sizes, 1)}
        leading = _leading(lines)
        self._gap_before = [
            index == 0 or _gap(lines[index - 1], lines[index], leading)
            for index in range(len(lines))
        ]

    def add_to(self, blocks: Collector) -> None:
        """Add the document's blocks to `blocks`, in order."""
        current: _Open | None = None
        for index, line in enumerate(self._lines):
            if blocks.full:
                return
            level = self._heading_level(index)
            item = _item_text(line.text)
            if level:
                _add(blocks, current)
                current = None
                blocks.add(BlockKind.HEADING, line.text, level=level, page=line.page)
            elif item is not None:
                _add(blocks, current)
                current = _Open(BlockKind.LIST_ITEM, item, line.page, line.x)
            elif current is not None and self._continues(index, current):
                current.text = _joined(current.text, line.text)
            else:
                _add(blocks, current)
                current = _Open(BlockKind.PARAGRAPH, line.text, line.page, line.x)
        _add(blocks, current)

    def _heading_level(self, index: int) -> int:
        """Return the level of the heading the line is, or 0 when it is none."""
        line = self._lines[index]
        if not _could_head(line.text):
            return 0
        if line.size in self._size_levels:
            return self._size_levels[line.size]
        numbered = NUMBERED_HEADING.match(line.text)
        on_its_own = self._gap_before[index] and (
            index + 1 == len(self._lines) or self._gap_before[index + 1]
        )
        if numbered is None or not on_its_own or not numbered.group(3).isupper():
            return 0
        parts = numbered.group(1) or numbered.group(2) or ""
        return min(parts.count(".") + 1, MAX_SIZE_LEVELS)

    def _continues(self, index: int, current: _Open) -> bool:
        """Whether the line goes on with the paragraph or list item being read."""
        line = self._lines[index]
        previous = self._lines[index - 1]
        if self._gap_before[index]:
            # A paragraph may run on to the next page, mid-sentence.
            return (
                line.page != previous.page
                and current.kind is BlockKind.PARAGRAPH
                and not current.text.endswith(SENTENCE_ENDS)
                and line.text[:1].islower()
            )
        if current.kind is BlockKind.LIST_ITEM:
            return line.x > current.marker_x + INDENT_TOLERANCE
        return True


def _add(blocks: Collector, current: _Open | None) -> None:
    if current is not None:
        blocks.add(current.kind, current.text, page=current.page)


def _body_size(lines: Sequence[_Line]) -> float:
    """Return the median font size of the lines, each size weighted by its characters."""
    weighted = sorted((line.size, len(line.text)) for line in lines)
    half = sum(weight for _, weight in weighted) / 2
    running = 0
    for size, weight in weighted:
        running += weight
        if running >= half:
            return size
    return 0.0


def _leading(lines: Sequence[_Line]) -> float:
    """Return the usual distance between the baselines of a line and the next on its page."""
    steps = [
        previous.bottom - line.y
        for previous, line in pairwise(lines)
        if previous.page == line.page and previous.bottom > line.y
    ]
    return statistics.median(steps) if steps else 0.0


def _gap(previous: _Line, line: _Line, leading: float) -> bool:
    """Whether a paragraph ends between two lines: a new page, column or a wide gap."""
    if previous.page != line.page or previous.bottom <= line.y:
        return True
    return leading > 0 and previous.bottom - line.y > PARAGRAPH_GAP_RATIO * leading


def _could_head(text: str) -> bool:
    """Whether a line could be a heading: short, with a letter, without a closing full stop."""
    return (
        len(text) <= HEADING_MAX_CHARACTERS
        and not text.endswith(".")
        and any(character.isalpha() for character in text)
    )


def _item_text(text: str) -> str | None:
    """Return a list item's text when the line starts one: a bullet dropped, a number kept."""
    if bullet := BULLET.match(text):
        return bullet.group(1)
    return text if NUMBERED_ITEM.match(text) else None


def _joined(text: str, line: str) -> str:
    """Return a paragraph's text with the next line added; a line-end hyphen may join a word."""
    if text.endswith("-") and len(text) > 1 and text[-2].isalpha() and line[:1].islower():
        return text[:-1] + line
    return f"{text} {line}"
