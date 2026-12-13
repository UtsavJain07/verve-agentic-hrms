"""Files for tests, built in code: valid and hostile PDFs and DOCX files.

No binary file is committed. Readable documents come from the seed's builders; the others are
the broken and hostile files the file gate names: a 30-page PDF, one with more text than is kept,
a scan without text, a locked PDF, a truncated one, random bytes behind a PDF header, a ZIP bomb,
a DOCX with a DOCTYPE, a macro-enabled one, a ZIP that is not a document, an OLE container, HTML
and an executable.
"""

import random
import zipfile
from collections.abc import Sequence
from typing import Final

from verve.core.storage import FileKind
from verve.seed.documents import (
    docx_document,
    docx_parts,
    image_only_pdf,
    pdf_document,
    zip_archive,
)

PDF_HEADER: Final = b"%PDF-1.7\n"
PDF_END: Final = b"\n%%EOF\n"
OLE_SIGNATURE: Final = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ELF_SIGNATURE: Final = b"\x7fELF\x02\x01\x01"
DOCX_MAIN_TYPE: Final = (
    b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
MACRO_MAIN_TYPE: Final = b"application/vnd.ms-word.document.macroEnabled.main+xml"
WORD_NAMESPACE: Final = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
# More characters than an extraction keeps (50,000), on fewer pages than it reads (20).
LONG_PAGES: Final = 15
LONG_LINES: Final = 50
LONG_LINE: Final = " ".join(["synthetic"] * 8)
# A bomb's entry of zeros: deflate packs it about a thousand times smaller.
BOMB_BYTES: Final = 2 * 1024 * 1024


def text_pdf(*lines: str) -> bytes:
    """Return a one-page PDF with these lines."""
    return pdf_document([lines or ("A short synthetic resume.",)])


def text_docx(*paragraphs: str) -> bytes:
    """Return a Word document with these paragraphs."""
    return docx_document(paragraphs or ("A short synthetic resume.",), heading=-1)


def numbered_pages_pdf(pages: int) -> bytes:
    """Return a PDF whose page n reads `Page n`."""
    return pdf_document([[f"Page {number}"] for number in range(1, pages + 1)])


def long_text_pdf() -> bytes:
    """Return a 15-page PDF holding more than 50,000 characters of text."""
    page = [f"{index:02d} {LONG_LINE}" for index in range(LONG_LINES)]
    return pdf_document([page] * LONG_PAGES, size=8)


def scanned_pdf() -> bytes:
    """Return a one-page PDF that is only an image, as a scan without a text layer."""
    return image_only_pdf()


def locked_pdf() -> bytes:
    """Return a PDF with an `/Encrypt` dictionary that no password opens."""
    return pdf_document([["Nobody can read this."]], locked=True)


def truncated_pdf() -> bytes:
    """Return a PDF cut short in its first object, its end marker kept so it still sniffs as one."""
    whole = text_pdf("This file was cut short.")
    return whole[: len(PDF_HEADER) + 12] + PDF_END


def garbage_pdf(seed: int = 5) -> bytes:
    """Return random bytes between a PDF header and an end marker."""
    return PDF_HEADER + random.Random(seed).randbytes(4096) + PDF_END


def zip_bomb_docx() -> bytes:
    """Return a Word document with an entry of zeros that unpacks a thousand times its size."""
    parts = docx_parts(["Nothing to see."])
    parts["word/media/zeros.bin"] = bytes(BOMB_BYTES)
    return zip_archive(parts, compression=zipfile.ZIP_DEFLATED)


def doctype_docx() -> bytes:
    """Return a Word document whose body declares a DOCTYPE with an entity."""
    parts = docx_parts(["Hello"])
    parts["word/document.xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE w:document [<!ENTITY name "expanded">]>'
        f'<w:document xmlns:w="{WORD_NAMESPACE}"><w:body>'
        "<w:p><w:r><w:t>&name;</w:t></w:r></w:p></w:body></w:document>"
    ).encode()
    return zip_archive(parts)


def macro_docx() -> bytes:
    """Return a macro-enabled Word document (`.docm`): its type says so, and it has macros."""
    parts = docx_parts(["Macros run here."])
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(
        DOCX_MAIN_TYPE, MACRO_MAIN_TYPE
    )
    parts["word/vbaProject.bin"] = OLE_SIGNATURE + bytes(504)
    return zip_archive(parts)


def body_docx(body: str) -> bytes:
    """Return a Word document whose `w:body` holds `body`, XML the test writes."""
    parts = docx_parts([])
    parts["word/document.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{WORD_NAMESPACE}">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode()
    return zip_archive(parts)


def plain_zip() -> bytes:
    """Return a ZIP that is not a Word document."""
    return zip_archive({"notes.txt": b"Not a Word document."})


def ole_document() -> bytes:
    """Return the start of an OLE container: a legacy `.doc`, or a password-protected DOCX."""
    return OLE_SIGNATURE + bytes(504)


def html_page() -> bytes:
    """Return an HTML page with a script."""
    return b"<!DOCTYPE html><html><body><script>alert('hello')</script></body></html>\n"


def elf_executable() -> bytes:
    """Return the start of a Linux executable."""
    return ELF_SIGNATURE + bytes(57)


def resume_file(kind: FileKind, lines: Sequence[str] = ("A short synthetic resume.",)) -> bytes:
    """Return a readable resume of `kind` with these lines."""
    return text_pdf(*lines) if kind is FileKind.PDF else text_docx(*lines)
