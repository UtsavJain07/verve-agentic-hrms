"""Reading Markdown and plain text policies into blocks, line by line.

Markdown:
- ATX headings (`## Scope`) and setext headings (a line underlined with `===` or `---`);
- list items starting with `-`, `*`, `+`, `1.` or `1)`, with the lines that continue them; a
  bullet is dropped, a number kept, since a numbered step is referred to by its number;
- pipe tables (a header row, then a separator row such as `| --- | :-: |`): one table block whose
  rows are the cells joined by ` | `, one row per line, the separator row left out;
- fenced code blocks, kept line by line as a paragraph; thematic breaks dropped;
- anything else is a paragraph, its lines joined by spaces, a quote's `>` dropped.
Links keep their text, and bold and code markers are dropped.

Plain text: paragraphs between blank lines, their lines joined by spaces; lines that start like
list items are list items. A heading is a line on its own between blank lines that is short (at
most 80 characters) and in capitals or title case, or a numbered line (`2 Scope`, `4.1 Carry
forward`) that starts its paragraph with a capital letter.
"""

import re
from collections.abc import Sequence
from typing import Final

from verve.modules.knowledge.parse import BlockKind, ParsedDocument
from verve.modules.knowledge.parse_blocks import Collector

ATX_HEADING: Final = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
SETEXT_UNDERLINE: Final = re.compile(r" {0,3}(=+|-+)[ \t]*$")
THEMATIC_BREAK: Final = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
LIST_ITEM: Final = re.compile(r"[ \t]*(?:([-*+\u2022])|(\d{1,9}[.)]))[ \t]+(\S.*)$")
FENCE: Final = re.compile(r" {0,3}(`{3,}|~{3,})")
TABLE_SEPARATOR: Final = re.compile(
    r"[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$"
)
QUOTE: Final = re.compile(r" {0,3}> ?")
CELL_BORDER: Final = re.compile(r"(?<!\\)\|")
IMAGE_OR_LINK: Final = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
STRONG: Final = re.compile(r"(\*\*|__)(\S(?:.*?\S)?)\1")
CODE_SPAN: Final = re.compile(r"`([^`]+)`")
# Plain text.
TEXT_HEADING_MAX: Final = 80
NUMBERED_LINE: Final = re.compile(r"(\d+(?:\.\d+)*)\.?[ \t]+(\S)")
WORD: Final = re.compile(r"[^\W\d_][\w'\u2019-]*")
SHORT_WORD_MAX: Final = 3
SENTENCE_CLOSERS: Final = (".", ":", ";", ",")


def read_markdown(text: str) -> ParsedDocument:
    """Read a Markdown file's text into blocks; see the module's description."""
    reader = _MarkdownReader(text.split("\n"))
    reader.read()
    return reader.blocks.result()


def read_text(text: str) -> ParsedDocument:
    """Read a plain text file's text into blocks; see the module's description."""
    blocks = Collector()
    for group in _groups(text.split("\n")):
        _text_group(blocks, group)
        if blocks.full:
            break
    return blocks.result()


class _MarkdownReader:
    """Reads Markdown lines into blocks, keeping the paragraph or list item being read."""

    def __init__(self, lines: Sequence[str]) -> None:
        self.blocks = Collector()
        self._lines = lines
        self._index = 0
        self._paragraph: list[str] = []
        self._item: list[str] = []

    def read(self) -> None:
        while self._index < len(self._lines) and not self.blocks.full:
            self._index = self._line(self._lines[self._index])
        self._flush()

    def _line(self, line: str) -> int:
        """Read the line at the current index; return the index of the next line to read."""
        if fence := FENCE.match(line):
            self._flush()
            return self._code(fence.group(1))
        if self._heading(line):
            return self._index + 1
        if not line.strip() or THEMATIC_BREAK.match(line):
            self._flush()
            return self._index + 1
        if self._table_starts(self._index):
            self._flush()
            return self._table()
        self._text_line(line)
        return self._index + 1

    def _heading(self, line: str) -> bool:
        """Add the heading the line is or completes; return whether it was one."""
        if heading := ATX_HEADING.match(line):
            self._flush()
            text, level = heading.group(2) or "", len(heading.group(1))
        elif self._paragraph and (underline := SETEXT_UNDERLINE.match(line)):
            text, level = " ".join(self._paragraph), 1 if underline.group(1)[0] == "=" else 2
            self._paragraph = []
        else:
            return False
        self.blocks.add(BlockKind.HEADING, _inline(text), level=level)
        return True

    def _text_line(self, line: str) -> None:
        """Start a list item with the line, or add it to the item or paragraph being read."""
        if item := LIST_ITEM.match(line):
            self._flush()
            self._item = [_item_text(item)]
            return
        if quote := QUOTE.match(line):
            line = line[quote.end() :]
        (self._item or self._paragraph).append(line.strip())

    def _table_starts(self, index: int) -> bool:
        following = self._lines[index + 1] if index + 1 < len(self._lines) else ""
        return (
            "|" in self._lines[index]
            and "|" in following
            and TABLE_SEPARATOR.match(following) is not None
        )

    def _table(self) -> int:
        """Read a pipe table from the current index; return the index after it."""
        rows = [_row_text(self._lines[self._index])]
        index = self._index + 2
        while index < len(self._lines) and self._lines[index].strip() and "|" in self._lines[index]:
            rows.append(_row_text(self._lines[index]))
            index += 1
        self.blocks.add(BlockKind.TABLE, "\n".join(rows))
        return index

    def _code(self, fence: str) -> int:
        """Read a fenced code block after its opening line; return the index after it."""
        index = self._index + 1
        code: list[str] = []
        while index < len(self._lines):
            line = self._lines[index]
            index += 1
            closing = line.strip()
            if closing.startswith(fence) and not closing.strip(fence[0]):
                break
            code.append(line)
        self.blocks.add(BlockKind.PARAGRAPH, "\n".join(code))
        return index

    def _flush(self) -> None:
        if self._paragraph:
            self.blocks.add(BlockKind.PARAGRAPH, _inline(" ".join(self._paragraph)))
        if self._item:
            self.blocks.add(BlockKind.LIST_ITEM, _inline(" ".join(self._item)))
        self._paragraph = []
        self._item = []


def _item_text(item: re.Match[str]) -> str:
    """Return a list item's first line: a bullet dropped, a number kept."""
    number = item.group(2)
    return item.group(3) if number is None else f"{number} {item.group(3)}"


def _row_text(line: str) -> str:
    """Return a table row's cells joined by ` | `, without the outer borders."""
    inner = line.strip()
    inner = inner.removeprefix("|")
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    cells = [_inline(cell.strip().replace("\\|", "|")) for cell in CELL_BORDER.split(inner)]
    return " | ".join(cells)


def _inline(text: str) -> str:
    """Return text without link targets, bold markers or code markers."""
    text = IMAGE_OR_LINK.sub(r"\1", text)
    text = STRONG.sub(r"\2", text)
    return CODE_SPAN.sub(r"\1", text)


def _groups(lines: Sequence[str]) -> list[list[str]]:
    """Return the runs of non-blank lines, without their trailing spaces."""
    groups: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.strip():
            current.append(line.rstrip())
        elif current:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def _text_group(blocks: Collector, group: Sequence[str]) -> None:
    """Add the blocks of one run of plain text lines: a heading, list items and paragraphs."""
    start = 0
    level = _text_heading_level(group)
    if level:
        blocks.add(BlockKind.HEADING, group[0], level=level)
        start = 1
    paragraph: list[str] = []
    item: list[str] = []
    for line in group[start:]:
        if marker := LIST_ITEM.match(line):
            _add_text(blocks, paragraph, item)
            paragraph, item = [], [_item_text(marker)]
        else:
            (item or paragraph).append(line.strip())
    _add_text(blocks, paragraph, item)


def _add_text(blocks: Collector, paragraph: Sequence[str], item: Sequence[str]) -> None:
    if paragraph:
        blocks.add(BlockKind.PARAGRAPH, " ".join(paragraph))
    if item:
        blocks.add(BlockKind.LIST_ITEM, " ".join(item))


def _text_heading_level(group: Sequence[str]) -> int:
    """Return the level of the heading that starts a run of lines, or 0 when it has none."""
    first = group[0].strip()
    if len(first) > TEXT_HEADING_MAX or first.endswith(SENTENCE_CLOSERS):
        return 0
    numbered = NUMBERED_LINE.match(first)
    if numbered and numbered.group(2).isupper():
        alone_or_followed = len(group) == 1 or not LIST_ITEM.match(group[1])
        return numbered.group(1).count(".") + 1 if alone_or_followed else 0
    return _short_line_level(first) if len(group) == 1 else 0


def _short_line_level(line: str) -> int:
    """Return 1 for a line in capitals, 2 for one in title case, else 0."""
    words = WORD.findall(line)
    if not words:
        return 0
    if line.upper() == line:
        return 1
    significant = [word for word in words if len(word) > SHORT_WORD_MAX]
    title_case = words[0][0].isupper() and all(word[0].isupper() for word in significant)
    return 2 if significant and title_case else 0
