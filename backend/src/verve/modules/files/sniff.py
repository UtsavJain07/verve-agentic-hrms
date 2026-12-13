"""Telling a file's kind from its bytes, never from its name or the type the client sent.

- PDF: the PDF header (version 1 or 2, `PDF_HEADERS`) at the start, and the end-of-file marker
  within the last 1,024 bytes.
- DOCX: a ZIP container that passes `docx_refusal`'s checks, made before any part is unpacked
  but the small `[Content_Types].xml`.
- PNG and JPEG by their signatures.
- Text: UTF-8 with no control character but tab, newline, carriage return and form feed. The
  name decides only whether text is Markdown (`.md`) or plain.

Anything else is no kind at all: a macro-enabled document, a ZIP that is not a Word document, a
legacy `.doc` or a password-protected DOCX (both OLE containers), HTML with a control character
in it, an executable. The extraction child runs the DOCX checks again before it reads a document.
"""

import io
import re
import struct
import zipfile
import zlib
from typing import Final
from xml.etree import ElementTree

from verve.core.storage import FileKind
from verve.modules.files.limits import (
    DOCX_MAX_CONTENT_TYPES_BYTES,
    DOCX_MAX_ENTRIES,
    DOCX_MAX_RATIO,
    DOCX_MAX_UNPACKED_BYTES,
    KIB,
    MIB,
)

PDF_HEADERS: Final = (b"%PDF-1.", b"%PDF-2.")
PDF_END_MARKER: Final = b"%%EOF"
PDF_TAIL_BYTES: Final = 1024
ZIP_SIGNATURE: Final = b"PK\x03\x04"
IMAGE_SIGNATURES: Final = (
    (b"\x89PNG\r\n\x1a\n", FileKind.PNG),
    (b"\xff\xd8\xff", FileKind.JPEG),
)
MARKDOWN_SUFFIX: Final = ".md"
# C0 and C1 controls and DEL, but tab, newline, form feed and carriage return.
CONTROL_CHARACTERS: Final = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")

# The parts of a Word document that the checks look at.
DOCUMENT_PART: Final = "word/document.xml"
CONTENT_TYPES_PART: Final = "[Content_Types].xml"
# Compared in lower case: macros under any spelling of the name refuse the file.
MACROS_PART: Final = "word/vbaproject.bin"
DOCUMENT_PART_NAME: Final = "/word/document.xml"
DOCX_MAIN_TYPE: Final = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
MACRO_ENABLED: Final = "macroenabled"
CONTENT_TYPES_NAMESPACE: Final = "{http://schemas.openxmlformats.org/package/2006/content-types}"
# A DOCTYPE could declare entities, and an entity could expand without end: both are refused
# before any XML parser sees the text.
DOCTYPE_OR_ENTITY: Final = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)
BYTE_ORDER_MARK: Final = "\ufeff"

# The ZIP's end record: signature, two disk numbers, the entries on this disk and in all, the
# central directory's size and offset, and the comment's length.
END_RECORD: Final = struct.Struct("<4s4H2LH")
END_RECORD_SIGNATURE: Final = b"PK\x05\x06"
MAX_COMMENT_BYTES: Final = 0xFFFF
ZIP64_LOCATOR_SIGNATURE: Final = b"PK\x06\x07"
ZIP64_LOCATOR_BYTES: Final = 20
# `zipfile` reads the whole central directory into memory, so its size is checked first. A
# thousand entries with ordinary names take a small part of this.
MAX_DIRECTORY_BYTES: Final = 1024 * 1024
ENCRYPTED_FLAG: Final = 0x1
# What reading a broken or hostile container may raise.
ZIP_ERRORS: Final = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    zlib.error,
    struct.error,
    EOFError,
    KeyError,
    NotImplementedError,
    OSError,
    RuntimeError,
    ValueError,
)


def sniff(data: bytes, *, declared_name: str) -> FileKind | None:
    """Return what `data` is, told from its content; `None` when it is none of the known kinds.

    Args:
        data: The file's bytes.
        declared_name: The name the client sent; it only tells Markdown from plain text.

    Returns:
        The kind, or `None`.
    """
    if is_pdf(data):
        return FileKind.PDF
    if data.startswith(ZIP_SIGNATURE):
        return FileKind.DOCX if docx_refusal(data) is None else None
    for signature, kind in IMAGE_SIGNATURES:
        if data.startswith(signature):
            return kind
    if not is_text(data):
        return None
    return FileKind.MARKDOWN if declared_name.lower().endswith(MARKDOWN_SUFFIX) else FileKind.TEXT


def is_pdf(data: bytes) -> bool:
    """Whether `data` starts like a PDF and has its end-of-file marker near the end."""
    return data.startswith(PDF_HEADERS) and PDF_END_MARKER in data[-PDF_TAIL_BYTES:]


def is_text(data: bytes) -> bool:
    """Whether `data` is UTF-8 text with no control character but tab and the line breaks."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return CONTROL_CHARACTERS.search(text) is None


def docx_refusal(data: bytes) -> str | None:
    """Return why `data` is not a Word document the platform accepts; `None` when it is one.

    The container is checked before any part is unpacked: at most 1,000 entries and 50 MiB
    unpacked in all, no entry unpacking to more than 200 times its packed size, no encrypted
    entry. Then `word/document.xml` must be present, macros (`word/vbaProject.bin`) absent, and
    `[Content_Types].xml` (at most 64 KiB, with no DOCTYPE or entity) must name
    `word/document.xml` a Word document: a macro-enabled one is refused.

    Args:
        data: The file's bytes.

    Returns:
        A short reason, for logs and the resume's `parse_error`, or `None`.
    """
    if not data.startswith(ZIP_SIGNATURE):
        return "The file is not a ZIP container, so it is not a Word document."
    refusal = _directory_refusal(data)
    if refusal is not None:
        return refusal
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            refusal = _archive_refusal(archive)
    except ZIP_ERRORS:
        refusal = "The ZIP container cannot be read."
    return refusal


def xml_text(raw: bytes) -> str | None:
    """Decode an XML part as UTF-8 for parsing; `None` if it is not, or declares a DOCTYPE.

    A DOCTYPE or entity declaration, in any letter case, refuses the part. Word writes its parts
    in UTF-8, so other encodings are refused too: they could hide a declaration from this check.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if DOCTYPE_OR_ENTITY.search(text):
        return None
    return text.removeprefix(BYTE_ORDER_MARK)


def _directory_refusal(data: bytes) -> str | None:
    """Check the ZIP's end record before `zipfile` reads the central directory it points to."""
    start = max(len(data) - END_RECORD.size - MAX_COMMENT_BYTES, 0)
    at = data.rfind(END_RECORD_SIGNATURE, start)
    if at < 0 or len(data) - at < END_RECORD.size:
        return "The ZIP container has no end record."
    if at >= ZIP64_LOCATOR_BYTES and data.startswith(
        ZIP64_LOCATOR_SIGNATURE, at - ZIP64_LOCATOR_BYTES
    ):
        return "The ZIP container is a ZIP64 one, which no document of this size needs."
    _, _, _, _, entries, directory_bytes, _, _ = END_RECORD.unpack_from(data, at)
    if entries > DOCX_MAX_ENTRIES or directory_bytes > MAX_DIRECTORY_BYTES:
        return f"The ZIP container has more than {DOCX_MAX_ENTRIES:,} entries."
    return None


def _archive_refusal(archive: zipfile.ZipFile) -> str | None:
    """Check an opened container's entries, then its parts."""
    entries = archive.infolist()
    refusal = _entries_refusal(entries) or _parts_refusal(entries)
    if refusal is not None:
        return refusal
    return _content_types_refusal(archive)


def _entries_refusal(entries: list[zipfile.ZipInfo]) -> str | None:
    """Check the entries' count, sizes, ratios and encryption, as the directory declares them."""
    if len(entries) > DOCX_MAX_ENTRIES:
        return f"The ZIP container has more than {DOCX_MAX_ENTRIES:,} entries."
    if sum(entry.file_size for entry in entries) > DOCX_MAX_UNPACKED_BYTES:
        return f"The ZIP container unpacks to more than {DOCX_MAX_UNPACKED_BYTES // MIB} MiB."
    for entry in entries:
        if entry.flag_bits & ENCRYPTED_FLAG:
            return "The ZIP container has an encrypted entry."
        # `zipfile` never unpacks more than an entry declares, so the declared sizes are a bound.
        if entry.file_size > DOCX_MAX_RATIO * max(entry.compress_size, 1):
            return f"An entry unpacks to more than {DOCX_MAX_RATIO} times its packed size."
    return None


def _parts_refusal(entries: list[zipfile.ZipInfo]) -> str | None:
    """Check that the document's part is there, and that macros are not."""
    names = {entry.filename for entry in entries}
    if DOCUMENT_PART not in names:
        return "The ZIP container has no word/document.xml, so it is not a Word document."
    if CONTENT_TYPES_PART not in names:
        return "The ZIP container has no [Content_Types].xml, so it is not a Word document."
    if any(name.lower() == MACROS_PART for name in names):
        return "The document holds macros (word/vbaProject.bin)."
    return None


def _content_types_refusal(archive: zipfile.ZipFile) -> str | None:
    """Check that the content types make `word/document.xml` a Word document without macros."""
    entry = archive.getinfo(CONTENT_TYPES_PART)
    if entry.file_size > DOCX_MAX_CONTENT_TYPES_BYTES:
        return f"[Content_Types].xml is larger than {DOCX_MAX_CONTENT_TYPES_BYTES // KIB} KiB."
    types = _overrides(archive.read(entry))
    if types is None:
        return "[Content_Types].xml is not well-formed XML, or declares a DOCTYPE or an entity."
    if any(MACRO_ENABLED in content_type for content_type in types.values()):
        return "The document is macro-enabled."
    if types.get(DOCUMENT_PART_NAME) != DOCX_MAIN_TYPE:
        return "[Content_Types].xml does not name word/document.xml a Word document."
    return None


def _overrides(raw: bytes) -> dict[str, str] | None:
    """Return the content type of each part named in an Override; `None` if it does not parse."""
    text = xml_text(raw)
    if text is None:
        return None
    try:
        # The text has no DOCTYPE and no entity declaration (`xml_text`).
        root = ElementTree.fromstring(text)  # noqa: S314
    except ElementTree.ParseError:
        return None
    overrides = root.iter(f"{CONTENT_TYPES_NAMESPACE}Override")
    return {_lowered(item, "PartName"): _lowered(item, "ContentType") for item in overrides}


def _lowered(element: ElementTree.Element, attribute: str) -> str:
    """Return an attribute's value, trimmed and in lower case: part names and types ignore case."""
    return element.get(attribute, "").strip().lower()
