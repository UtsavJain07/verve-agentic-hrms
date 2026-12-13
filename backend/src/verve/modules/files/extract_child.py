"""The process that reads a document's text: `python -I -m verve.modules.files.extract_child KIND`.

`extract.extract_text` starts it with the file's bytes on stdin and reads one JSON object from
its stdout: `status` (`parsed`, `empty`, `encrypted` or `unreadable`), `text`, `truncated`,
`pages` and `error`. Before it parses anything the process limits its own CPU time and, on
Linux, its address space, so a file that makes a parser spin or allocate without end stops here;
a crash only ends this process, which the parent reads as `unreadable`.

- PDF, with PDFium: a password (or a security handler PDFium does not know) is `encrypted`, any
  other load error `unreadable`. The text of the first 20 pages is read, page after page; `pages`
  counts them all.
- DOCX, with the standard library: the container is checked again as at upload, a
  `word/document.xml` that declares a DOCTYPE or an entity is refused, and the text of its runs
  is collected paragraph by paragraph: `w:t` as it is, `w:tab` as a tab, `w:br` and `w:cr` as line
  breaks. `pages` stays empty, since a Word file has no fixed pages.

The text is then normalized: line breaks become newlines; control characters but newline and tab
are removed, and lone surrogates too; then NFC; spaces at the end of lines are dropped, more than
two blank lines in a row made two, and the whole trimmed and cut at 50,000 characters. Nothing
left is `empty`, such as a scanned document without a text layer.
"""

import io
import json
import re
import resource
import sys
import unicodedata
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import asdict
from typing import Any, Final
from xml.etree import ElementTree

import pypdfium2 as pdfium  # type: ignore[import-untyped]

from verve.core.storage import FileKind
from verve.modules.files.extract import (
    LOCKED_REASON,
    NO_TEXT_REASON,
    READABLE,
    Extraction,
    ExtractionStatus,
)
from verve.modules.files.limits import (
    EXTRACT_ADDRESS_SPACE_BYTES,
    EXTRACT_CPU_SECONDS,
    EXTRACT_MAX_CHARACTERS,
    EXTRACT_MAX_PAGES,
    PLATFORM_MAX_BYTES,
)
from verve.modules.files.sniff import DOCUMENT_PART, ZIP_ERRORS, docx_refusal, xml_text

# PDFium's load errors that mean the file is locked: a password, or an unknown security handler.
LOCKED: Final = frozenset({pdfium.raw.FPDF_ERR_PASSWORD, pdfium.raw.FPDF_ERR_SECURITY})
PAGE_BREAK: Final = "\n\n"
# Text is collected up to this many characters before normalizing, which only ever shortens it.
RAW_CHARACTERS_MAX: Final = 4 * EXTRACT_MAX_CHARACTERS
# The document's XML is parsed in slices, so collecting can stop early.
FEED_CHARACTERS: Final = 64 * 1024
WORD_NAMESPACES: Final = frozenset(
    {
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
        # Strict Open XML, which Word can also save.
        "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
    }
)
# What a run's elements stand for, but `w:t`, which is its own text.
RUN_BREAKS: Final = {"tab": "\t", "br": "\n", "cr": "\n"}
LINE_BREAKS: Final = re.compile(r"\r\n?")
# C0 and C1 controls and DEL but tab and newline, and lone surrogates.
UNWANTED: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
LINE_END_SPACES: Final = re.compile(r"[^\S\n]+$", re.MULTILINE)
EXTRA_BLANK_LINES: Final = re.compile(r"\n{4,}")
TWO_BLANK_LINES: Final = "\n\n\n"


def main(arguments: Sequence[str]) -> int:
    """Read a file on stdin and write what its text reads on stdout.

    Args:
        arguments: The command's arguments: the kind's MIME type.

    Returns:
        The exit status: 0 whenever an answer was written.
    """
    limit_resources()
    data = sys.stdin.buffer.read(PLATFORM_MAX_BYTES + 1)
    kind = _kind(arguments)
    if kind is None:
        extraction = Extraction(ExtractionStatus.UNREADABLE, error="Unknown kind of file.")
    else:
        extraction = extract(data, kind)
    sys.stdout.buffer.write(json.dumps(asdict(extraction), ensure_ascii=False).encode())
    sys.stdout.buffer.flush()
    return 0


def limit_resources(platform: str = sys.platform) -> None:
    """Limit this process's CPU time and, on Linux, its address space.

    Args:
        platform: The operating system, as `sys.platform` names it; macOS does not enforce a
            limit on the address space, so there it is not set.
    """
    _lower(resource.RLIMIT_CPU, EXTRACT_CPU_SECONDS)
    if platform == "linux":
        _lower(resource.RLIMIT_AS, EXTRACT_ADDRESS_SPACE_BYTES)


def extract(data: bytes, kind: FileKind) -> Extraction:
    """Read the text of a PDF or DOCX file in this process; see the module's description."""
    return read_pdf(data) if kind is FileKind.PDF else read_docx(data)


def read_pdf(data: bytes) -> Extraction:
    """Read the text of a PDF's first 20 pages."""
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if exc.err_code in LOCKED:
            return Extraction(ExtractionStatus.ENCRYPTED, error=LOCKED_REASON)
        return Extraction(ExtractionStatus.UNREADABLE, error=f"PDFium could not open it: {exc}")
    try:
        pages: int = len(document)
        texts: list[str] = []
        budget = RAW_CHARACTERS_MAX
        for index in range(min(pages, EXTRACT_MAX_PAGES)):
            text = _page_text(document, index, budget)
            texts.append(text)
            budget -= len(text)
            if budget <= 0:
                break
    except pdfium.PdfiumError as exc:
        return Extraction(ExtractionStatus.UNREADABLE, error=f"PDFium could not read it: {exc}")
    finally:
        document.close()
    truncated = pages > EXTRACT_MAX_PAGES or budget <= 0
    return finished(PAGE_BREAK.join(texts), truncated=truncated, pages=pages)


def read_docx(data: bytes) -> Extraction:
    """Read the text of a Word document's paragraphs."""
    refusal = docx_refusal(data)
    if refusal is not None:
        return Extraction(ExtractionStatus.UNREADABLE, error=refusal)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            raw = archive.read(DOCUMENT_PART)
    except ZIP_ERRORS:
        return Extraction(ExtractionStatus.UNREADABLE, error=f"{DOCUMENT_PART} cannot be unpacked.")
    xml = xml_text(raw)
    if xml is None:
        return Extraction(
            ExtractionStatus.UNREADABLE,
            error="word/document.xml is not UTF-8, or declares a DOCTYPE or an entity.",
        )
    try:
        text, complete = _document_text(xml)
    except ElementTree.ParseError:
        return Extraction(
            ExtractionStatus.UNREADABLE, error="word/document.xml is not well-formed XML."
        )
    return finished(text, truncated=not complete, pages=None)


def finished(text: str, *, truncated: bool, pages: int | None) -> Extraction:
    """Normalize the text read out of a file, and cut it at 50,000 characters."""
    normalized = normalize(text)
    if not normalized:
        return Extraction(ExtractionStatus.EMPTY, pages=pages, error=NO_TEXT_REASON)
    return Extraction(
        ExtractionStatus.PARSED,
        text=normalized[:EXTRACT_MAX_CHARACTERS],
        truncated=truncated or len(normalized) > EXTRACT_MAX_CHARACTERS,
        pages=pages,
    )


def normalize(text: str) -> str:
    """Return text in NFC without control characters but newline and tab, and tidied up."""
    # Composed once the removed characters are gone, since one may sit inside a sequence.
    text = unicodedata.normalize("NFC", UNWANTED.sub("", LINE_BREAKS.sub("\n", text)))
    text = LINE_END_SPACES.sub("", text)
    return EXTRA_BLANK_LINES.sub(TWO_BLANK_LINES, text).strip()


class _RunText:
    """Collects the text of a Word document's runs as the parser reaches their elements.

    Attributes:
        pieces: The text so far, piece by piece.
        size: How many characters `pieces` holds.
    """

    def __init__(self) -> None:
        self.pieces: list[str] = []
        self.size = 0
        # How many runs (`w:r`) the parser is inside: a tab outside one is a tab stop's setting.
        self._runs = 0

    def handle(self, event: str, element: ElementTree.Element) -> None:
        """Take one parser event: the start or the end of an element."""
        name = _word_name(element.tag)
        if name == "r":
            self._runs += 1 if event == "start" else -1
        elif event == "end" and name is not None:
            self._end(name, element)

    def _end(self, name: str, element: ElementTree.Element) -> None:
        if name == "p":
            self._add("\n")
            # The paragraph is done with: dropping its children keeps memory flat.
            element.clear()
        elif self._runs > 0 and name == "t":
            self._add(element.text or "")
        elif self._runs > 0 and name in RUN_BREAKS:
            self._add(RUN_BREAKS[name])

    def _add(self, piece: str) -> None:
        self.pieces.append(piece)
        self.size += len(piece)


def _document_text(xml: str) -> tuple[str, bool]:
    """Return the text of a document's runs, and whether all of it was collected."""
    # The text has no DOCTYPE and no entity declaration (`xml_text`).
    parser: ElementTree.XMLPullParser[ElementTree.Element] = ElementTree.XMLPullParser(
        events=("start", "end")
    )
    runs = _RunText()
    for start in range(0, len(xml), FEED_CHARACTERS):
        parser.feed(xml[start : start + FEED_CHARACTERS])
        for event, element in _events(parser):
            runs.handle(event, element)
        if runs.size > RAW_CHARACTERS_MAX:
            return "".join(runs.pieces), False
    parser.close()
    for event, element in _events(parser):
        runs.handle(event, element)
    return "".join(runs.pieces), True


def _events(
    # Quoted: the parser class is generic in the type stubs only.
    parser: "ElementTree.XMLPullParser[ElementTree.Element]",
) -> Iterator[tuple[str, ElementTree.Element]]:
    """Yield the parser's pending events that start or end an element."""
    for item in parser.read_events():
        match item:
            case (str() as event, ElementTree.Element() as element):
                yield event, element


def _page_text(document: Any, index: int, budget: int) -> str:
    """Return the text of one page, at most `budget` characters of it."""
    page = document[index]
    try:
        textpage = page.get_textpage()
        try:
            count = min(textpage.count_chars(), budget)
            text: str = textpage.get_text_range(count=count) if count > 0 else ""
        finally:
            textpage.close()
    finally:
        page.close()
    return text


def _word_name(tag: str) -> str | None:
    """Return the local name of an element of Word's namespace; `None` for any other."""
    namespace, _, name = tag.rpartition("}")
    return name if f"{namespace}}}" in WORD_NAMESPACES else None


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
