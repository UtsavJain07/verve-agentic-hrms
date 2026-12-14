"""Reading a Word policy into blocks with the standard library.

The container is checked again as at upload (`sniff.docx_refusal`: entries, sizes, ratios, the
content types, no macros), and a `word/document.xml` that declares a DOCTYPE or an entity is
refused (`sniff.xml_text`), so no entity is ever expanded. The document is parsed as a stream:

- a paragraph styled `Title` or `Heading1` to `Heading6` is a heading of that level (`Title`
  is level 1); otherwise its outline level (`w:outlineLvl`, 0 for level 1) makes it one;
- a paragraph with numbering (`w:numPr`) is a list item; when `word/numbering.xml` (read if at
  most 1 MiB) counts its list level in decimals, its number goes in front (`3. `), counted as
  Word does: on through the document for each list, a level starting again under a new item of
  a level above it;
- a table (`w:tbl`) is one table block: each row's cells joined by ` | `, one row per line; the
  paragraphs of a cell are joined by spaces, and a table inside a cell becomes part of its text;
- any other paragraph is a paragraph. Runs give their text (`w:t`), tabs as spaces and breaks
  (`w:br`, `w:cr`) as line breaks.
"""

import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Final
from xml.etree import ElementTree

from verve.modules.files.sniff import DOCUMENT_PART, ZIP_ERRORS, docx_refusal, xml_text
from verve.modules.knowledge.limits import PARSE_MAX_CHARACTERS
from verve.modules.knowledge.parse import BlockKind, ParsedDocument, ParseStatus
from verve.modules.knowledge.parse_blocks import Collector

WORD_NAMESPACES: Final = (
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    # Strict Open XML, which Word can also save.
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
)
# The document's XML is parsed in slices, so collecting can stop early.
FEED_CHARACTERS: Final = 64 * 1024
HEADING_STYLE: Final = re.compile(r"heading\s*([1-6])", re.IGNORECASE)
TITLE_STYLE: Final = "title"
# Outline levels 0 to 5 are headings 1 to 6; 9 is body text.
MAX_OUTLINE_LEVEL: Final = 5
RUN_BREAKS: Final = {"tab": " ", "br": "\n", "cr": "\n"}
CELL_SEPARATOR: Final = " | "
DOCTYPE_REASON: Final = "The Word document declares a DOCTYPE or an entity, which is not read."
MALFORMED_REASON: Final = "The Word document's text is not well-formed XML."
NUMBERING_PART: Final = "word/numbering.xml"
NUMBERING_MAX_BYTES: Final = 1024 * 1024
DECIMAL: Final = "decimal"
# `w:numId` 0 takes a paragraph's numbering away.
NO_LIST: Final = "0"

# Where each decimal list level starts counting, by list (`w:numId`) and level (`w:ilvl`).
type Starts = dict[tuple[str, int], int]


def read_docx(data: bytes) -> ParsedDocument:
    """Read a Word document's blocks; see the module's description."""
    refusal = docx_refusal(data)
    if refusal is not None:
        return ParsedDocument(ParseStatus.UNREADABLE, error=refusal)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            raw = archive.read(DOCUMENT_PART)
            starts = _numbering(archive)
    except ZIP_ERRORS:
        return ParsedDocument(
            ParseStatus.UNREADABLE, error="The Word document's text cannot be unpacked."
        )
    xml = xml_text(raw)
    if xml is None:
        return ParsedDocument(ParseStatus.UNREADABLE, error=DOCTYPE_REASON)
    reader = _DocumentReader(starts)
    try:
        reader.read(xml)
    except ElementTree.ParseError:
        return ParsedDocument(ParseStatus.UNREADABLE, error=MALFORMED_REASON)
    return reader.blocks.result()


@dataclass(slots=True)
class _Paragraph:
    """A paragraph being read: its text so far and what its properties make it."""

    pieces: list[str] = field(default_factory=list)
    style: str | None = None
    outline: int | None = None
    numbered: bool = False
    list_id: str | None = None
    list_level: int = 0

    def block(self) -> tuple[BlockKind, int]:
        """Return what the paragraph is: its kind and, for a heading, its level."""
        style = (self.style or "").lower()
        if style == TITLE_STYLE:
            return BlockKind.HEADING, 1
        if heading := HEADING_STYLE.fullmatch(style):
            return BlockKind.HEADING, int(heading.group(1))
        if self.outline is not None and 0 <= self.outline <= MAX_OUTLINE_LEVEL:
            return BlockKind.HEADING, self.outline + 1
        if self.numbered and self.list_id != NO_LIST:
            return BlockKind.LIST_ITEM, 0
        return BlockKind.PARAGRAPH, 0


@dataclass(slots=True)
class _Table:
    """A table being read: its finished rows, and the row and cell being read."""

    rows: list[str] = field(default_factory=list)
    cells: list[str] = field(default_factory=list)
    cell: list[str] = field(default_factory=list)


class _DocumentReader:
    """Turns the parser's start and end events into blocks."""

    def __init__(self, starts: Starts) -> None:
        self.blocks = Collector()
        self._starts = starts
        self._counts: dict[tuple[str, int], int] = {}
        self._paragraphs: list[_Paragraph] = []
        self._tables: list[_Table] = []
        self._runs = 0
        self._characters = 0

    def read(self, xml: str) -> None:
        """Parse the document's XML, which has no DOCTYPE and no entity declaration."""
        parser: ElementTree.XMLPullParser[ElementTree.Element] = ElementTree.XMLPullParser(
            events=("start", "end")
        )
        for start in range(0, len(xml), FEED_CHARACTERS):
            parser.feed(xml[start : start + FEED_CHARACTERS])
            self._take(parser)
            if self.blocks.full or self._characters > 2 * PARSE_MAX_CHARACTERS:
                self.blocks.truncated = True
                return
        parser.close()
        self._take(parser)

    def _take(self, parser: "ElementTree.XMLPullParser[ElementTree.Element]") -> None:
        for item in parser.read_events():
            match item:
                case ("start", ElementTree.Element() as element):
                    self._start(_word_name(element.tag))
                case ("end", ElementTree.Element() as element):
                    self._end(_word_name(element.tag), element)

    def _start(self, name: str | None) -> None:
        if name == "p":
            self._paragraphs.append(_Paragraph())
        elif name == "r":
            self._runs += 1
        elif name == "tbl":
            self._tables.append(_Table())
        elif name == "numPr" and self._paragraphs:
            self._paragraphs[-1].numbered = True

    def _end(self, name: str | None, element: ElementTree.Element) -> None:
        if name is None:
            return
        if name == "r":
            self._runs -= 1
        elif name == "p":
            self._paragraph_ends(element)
        elif name in {"t", "tab", "br", "cr"} and self._runs > 0 and self._paragraphs:
            piece = (element.text or "") if name == "t" else RUN_BREAKS[name]
            self._paragraphs[-1].pieces.append(piece)
            self._characters += len(piece)
        elif name == "pStyle" and self._paragraphs:
            self._paragraphs[-1].style = _value(element)
        elif name == "outlineLvl" and self._paragraphs:
            self._paragraphs[-1].outline = _number(_value(element))
        elif name == "numId" and self._paragraphs:
            self._paragraphs[-1].list_id = _value(element)
        elif name == "ilvl" and self._paragraphs:
            self._paragraphs[-1].list_level = _number(_value(element)) or 0
        elif name in {"tc", "tr", "tbl"} and self._tables:
            self._table_part_ends(name)

    def _paragraph_ends(self, element: ElementTree.Element) -> None:
        paragraph = self._paragraphs.pop() if self._paragraphs else _Paragraph()
        text = "".join(paragraph.pieces)
        # The paragraph is done with: dropping its children keeps memory flat.
        element.clear()
        if self._paragraphs:
            # A paragraph inside another one, such as a text box's: part of the outer one.
            self._paragraphs[-1].pieces.append(" " + text)
        elif self._tables:
            self._tables[-1].cell.append(text.strip())
        else:
            kind, level = paragraph.block()
            if kind is BlockKind.LIST_ITEM:
                text = self._list_number(paragraph) + text
            self.blocks.add(kind, text, level=level)

    def _list_number(self, paragraph: _Paragraph) -> str:
        """Return a list item's number and a space, as Word shows it; empty when it has none."""
        key = (paragraph.list_id or "", paragraph.list_level)
        if key not in self._starts:
            return ""
        number = self._counts.get(key, self._starts[key] - 1) + 1
        self._counts[key] = number
        # A new item of a level starts the levels below it again.
        for deeper in [k for k in self._counts if k[0] == key[0] and k[1] > key[1]]:
            del self._counts[deeper]
        return f"{number}. "

    def _table_part_ends(self, name: str) -> None:
        table = self._tables[-1]
        if name == "tc":
            table.cells.append(" ".join(piece for piece in table.cell if piece))
            table.cell = []
        elif name == "tr":
            if any(table.cells):
                table.rows.append(CELL_SEPARATOR.join(table.cells))
            table.cells = []
        else:
            self._tables.pop()
            text = "\n".join(table.rows)
            if self._tables:
                # A table inside a cell: its rows become part of the cell's text.
                self._tables[-1].cell.append(text.replace("\n", "; "))
            else:
                self.blocks.add(BlockKind.TABLE, text)


def _word_name(tag: str) -> str | None:
    """Return the local name of an element of Word's namespace; `None` for any other."""
    namespace, _, name = tag.rpartition("}")
    return name if namespace.lstrip("{") in WORD_NAMESPACES else None


def _value(element: ElementTree.Element, name: str = "val") -> str | None:
    """Return an element's `w:val` (or other `w:` attribute), in either of Word's namespaces."""
    for namespace in WORD_NAMESPACES:
        value = element.get(f"{{{namespace}}}{name}")
        if value is not None:
            return value
    return None


def _numbering(archive: zipfile.ZipFile) -> Starts:
    """Read where the document's decimal list levels start; `{}` without a readable part."""
    try:
        info = archive.getinfo(NUMBERING_PART)
    except KeyError:
        return {}
    xml = xml_text(archive.read(info)) if info.file_size <= NUMBERING_MAX_BYTES else None
    if xml is None:
        return {}
    try:
        root = ElementTree.fromstring(xml)  # noqa: S314 - no DOCTYPE or entity, so none expands
    except ElementTree.ParseError:
        return {}
    kinds = {
        _value(element, "abstractNumId"): _decimal_levels(element)
        for element in _children(root, "abstractNum")
    }
    starts: Starts = {}
    for element in _children(root, "num"):
        list_id = _value(element, "numId")
        kind = next((_value(base) for base in _children(element, "abstractNumId")), None)
        levels = dict(kinds.get(kind, {}))
        for override in _children(element, "lvlOverride"):
            level = _number(_value(override, "ilvl"))
            start = next((_number(_value(s)) for s in _children(override, "startOverride")), None)
            if level in levels and start is not None:
                levels[level] = start
        if list_id is not None:
            starts.update({(list_id, level): start for level, start in levels.items()})
    return starts


def _decimal_levels(abstract: ElementTree.Element) -> dict[int, int]:
    """Return where each decimal level of a list kind starts, by level."""
    levels: dict[int, int] = {}
    for level in _children(abstract, "lvl"):
        number = _number(_value(level, "ilvl"))
        formats = [_value(item) for item in _children(level, "numFmt")]
        start = next((_number(_value(item)) for item in _children(level, "start")), None)
        if number is not None and formats == [DECIMAL]:
            levels[number] = 1 if start is None else start
    return levels


def _children(element: ElementTree.Element, name: str) -> list[ElementTree.Element]:
    """Return an element's children of Word's namespace named `name`."""
    return [child for child in element if _word_name(child.tag) == name]


def _number(value: str | None) -> int | None:
    """Return a whole number attribute's value; `None` when it is missing or not a number."""
    if value is None or not value.strip().isdigit():
        return None
    return int(value)
