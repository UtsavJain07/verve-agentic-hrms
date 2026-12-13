"""Sniffing: a file's kind comes from its bytes, and a DOCX passes its container checks first."""

import struct
import zipfile
from collections.abc import Callable
from typing import Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from testkit import files
from verve.core.storage import FileKind
from verve.modules.files.sniff import (
    END_RECORD_SIGNATURE,
    ZIP64_LOCATOR_SIGNATURE,
    ZIP_SIGNATURE,
    docx_refusal,
    is_pdf,
    sniff,
    xml_text,
)
from verve.seed.documents import docx_parts, zip_archive

MAIN_TYPE: Final = (
    b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
MACRO_TYPE: Final = b"application/vnd.ms-word.document.macroEnabled.main+xml"
# The UTF-8 bytes of a byte order mark, and of an e with an acute accent.
UTF8_BOM: Final = b"\xef\xbb\xbf"
E_ACUTE: Final = b"\xc3\xa9"


def kind_of(data: bytes, name: str = "upload.bin") -> FileKind | None:
    return sniff(data, declared_name=name)


def docx_with(changes: dict[str, bytes | None]) -> bytes:
    """A Word document with parts replaced, or removed where the change is `None`."""
    parts = docx_parts(["Hello"])
    for name, value in changes.items():
        if value is None:
            parts.pop(name)
        else:
            parts[name] = value
    return zip_archive(parts)


def content_types(data: bytes) -> bytes:
    return docx_with({"[Content_Types].xml": data})


def edited_types(old: bytes, new: bytes) -> bytes:
    return content_types(docx_parts([])["[Content_Types].xml"].replace(old, new))


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (files.text_pdf(), FileKind.PDF),
        (files.text_docx(), FileKind.DOCX),
        (b"\x89PNG\r\n\x1a\n" + bytes(16), FileKind.PNG),
        (b"\xff\xd8\xff\xe0" + bytes(16), FileKind.JPEG),
        (b"Plain words, a tab\tand lines\r\n, a form feed\f and caf" + E_ACUTE, FileKind.TEXT),
    ],
    ids=["pdf", "docx", "png", "jpeg", "text"],
)
def test_kinds_are_told_from_content(data: bytes, kind: FileKind) -> None:
    assert kind_of(data) is kind


def test_the_name_never_changes_a_kind_but_tells_markdown_from_text() -> None:
    assert kind_of(files.text_pdf(), "resume.docx") is FileKind.PDF
    assert kind_of(files.text_docx(), "resume.pdf") is FileKind.DOCX
    assert kind_of(b"# Notes\n", "notes.MD") is FileKind.MARKDOWN
    assert kind_of(b"# Notes\n", "notes.txt") is FileKind.TEXT


@pytest.mark.parametrize(
    "data",
    [
        files.ole_document(),
        files.elf_executable(),
        files.plain_zip(),
        files.macro_docx(),
        files.zip_bomb_docx(),
        b"\x00\x01binary",
        b"caf\xe9 in Latin-1",
        b"a bell \x07 rings",
        b"a C1 control \xc2\x85 here",
    ],
    ids=["ole", "elf", "zip", "docm", "zip-bomb", "nul", "latin-1", "bell", "c1-control"],
)
def test_other_files_are_no_kind(data: bytes) -> None:
    assert kind_of(data) is None


def test_html_is_only_text() -> None:
    assert kind_of(files.html_page(), "page.html") is FileKind.TEXT


@pytest.mark.parametrize(
    ("data", "pdf"),
    [
        (b"%PDF-1.7\n1 0 obj\n%%EOF", True),
        (b"%PDF-2.0\n%%EOF\n", True),
        (b"%PDF-3.0\n%%EOF\n", False),
        (b" %PDF-1.7\n%%EOF\n", False),
        (b"%PDF-1.7\n", False),
        # The whole end marker must be within the last 1,024 bytes.
        (b"%PDF-1.7\n%%EOF" + bytes(1019), True),
        (b"%PDF-1.7\n%%EOF" + bytes(1020), False),
    ],
)
def test_a_pdf_has_its_header_first_and_its_end_marker_near_the_end(data: bytes, pdf: bool) -> None:
    assert is_pdf(data) is pdf


def test_a_word_document_passes() -> None:
    assert docx_refusal(files.text_docx()) is None


def many_entries() -> bytes:
    media = {f"word/media/{number}.txt": b"x" for number in range(997)}
    return zip_archive(docx_parts(["Hello"]) | media)


def unpacked_too_much() -> bytes:
    parts = docx_parts(["Hello"]) | {"word/media/large.bin": bytes(51 * 1024 * 1024)}
    return zip_archive(parts, compression=zipfile.ZIP_DEFLATED)


def encrypted_entry() -> bytes:
    archive = bytearray(files.text_docx())
    # Mark the first entry encrypted in the central directory, as a password-protected ZIP has.
    directory = archive.index(b"PK\x01\x02")
    flags = struct.unpack_from("<H", archive, directory + 8)[0]
    struct.pack_into("<H", archive, directory + 8, flags | 0x1)
    return bytes(archive)


def zip64_locator() -> bytes:
    archive = files.text_docx()
    end = archive.rindex(END_RECORD_SIGNATURE)
    return archive[:end] + ZIP64_LOCATOR_SIGNATURE + bytes(16) + archive[end:]


def too_many_in_end_record() -> bytes:
    archive = bytearray(files.text_docx())
    end = archive.rindex(END_RECORD_SIGNATURE)
    struct.pack_into("<H", archive, end + 10, 1001)
    return bytes(archive)


def broken_directory() -> bytes:
    archive = files.text_docx()
    return archive[:200] + archive[-22:]


@pytest.mark.parametrize(
    ("build", "reason"),
    [
        (lambda: b"%PDF-1.7\n", "not a ZIP"),
        (lambda: ZIP_SIGNATURE + bytes(64), "no end record"),
        (lambda: files.text_docx()[:-30], "no end record"),
        (zip64_locator, "ZIP64"),
        (too_many_in_end_record, "more than 1,000 entries"),
        (broken_directory, "cannot be read"),
        (many_entries, "more than 1,000 entries"),
        (unpacked_too_much, "more than 50 MiB"),
        (files.zip_bomb_docx, "200 times"),
        (encrypted_entry, "encrypted"),
        (lambda: docx_with({"word/document.xml": None}), "no word/document.xml"),
        (lambda: docx_with({"[Content_Types].xml": None}), "no [Content_Types].xml"),
        (files.macro_docx, "macros"),
        (lambda: docx_with({"word/vbaProject.bin": b"x"}), "macros"),
        (lambda: content_types(b" " * (64 * 1024 + 1)), "larger than 64 KiB"),
        (lambda: content_types(b"<Types"), "not well-formed"),
        (lambda: content_types(b'<!DOCTYPE Types [<!ENTITY a "b">]><Types/>'), "DOCTYPE"),
        (lambda: content_types("<Types>x</Types>".encode("utf-16")), "not well-formed"),
        (lambda: edited_types(MAIN_TYPE, MACRO_TYPE), "macro-enabled"),
        (
            lambda: edited_types(b"/word/document.xml", b"/word/other.xml"),
            "does not name word/document.xml",
        ),
    ],
    ids=[
        "pdf",
        "zip-header-only",
        "cut-short",
        "zip64",
        "end-record-count",
        "broken-directory",
        "entries",
        "unpacked",
        "ratio",
        "encrypted",
        "no-document",
        "no-content-types",
        "docm",
        "vba-project",
        "content-types-size",
        "content-types-xml",
        "content-types-doctype",
        "content-types-utf16",
        "macro-type",
        "no-main-type",
    ],
)
def test_a_container_that_is_not_an_accepted_word_document_is_refused(
    build: Callable[[], bytes], reason: str
) -> None:
    refusal = docx_refusal(build())

    assert refusal is not None
    assert reason in refusal


def test_part_names_and_types_are_compared_without_case() -> None:
    shouted = (
        docx_parts([])["[Content_Types].xml"]
        .replace(b"/word/document.xml", b"/WORD/Document.XML")
        .replace(MAIN_TYPE, MAIN_TYPE.upper())
    )

    assert docx_refusal(content_types(shouted)) is None


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        (b"<a/>", "<a/>"),
        (UTF8_BOM + b"<a>" + E_ACUTE + b"</a>", "<a>" + E_ACUTE.decode() + "</a>"),
        (b"<!DOCTYPE a><a/>", None),
        (b"<!doctype a><a/>", None),
        (b'<!ENTITY a "b"><a/>', None),
        (b"<! entity a><a/>", None),
        ("<a/>".encode("utf-16"), None),
    ],
)
def test_xml_parts_are_utf8_without_doctype_or_entities(raw: bytes, text: str | None) -> None:
    assert xml_text(raw) == text


@given(st.binary(max_size=2048))
def test_sniffing_any_bytes_returns_a_kind_or_none(data: bytes) -> None:
    assert kind_of(data) in {*FileKind, None}


@given(st.binary(max_size=2048))
def test_checking_any_zip_shaped_bytes_returns_a_reason(data: bytes) -> None:
    assert isinstance(docx_refusal(ZIP_SIGNATURE + data), str)
