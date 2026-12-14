"""Checking an upload: the cap, an empty file, the kind by content, and a clean file name."""

import hashlib
import io
import unicodedata
from typing import Final

import pytest
from fastapi import UploadFile
from hypothesis import given
from hypothesis import strategies as st

from testkit import files
from verve.core.storage import FileKind
from verve.modules.files.limits import FILENAME_MAX
from verve.modules.files.uploads import (
    EmptyFile,
    FileTooLarge,
    UnsupportedFileType,
    check_upload,
    clean_filename,
    size_label,
    unsupported_detail,
)

RESUME_KINDS: Final = frozenset({FileKind.PDF, FileKind.DOCX})
CAP: Final = 4096


def upload(data: bytes, name: str | None = "resume.pdf") -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name)


async def check(data: bytes, name: str | None = "resume.pdf", cap: int = CAP) -> object:
    return await check_upload(upload(data, name), allowed=RESUME_KINDS, max_bytes=cap)


async def test_a_resume_is_read_hashed_and_named_by_its_content() -> None:
    data = files.text_pdf()

    checked = await check_upload(upload(data, "My CV.docx"), allowed=RESUME_KINDS, max_bytes=CAP)

    assert checked.kind is FileKind.PDF
    assert checked.data == data
    assert checked.sha256 == hashlib.sha256(data).digest()
    assert checked.filename == "My CV.pdf"


async def test_a_file_of_exactly_the_cap_passes_and_one_byte_more_is_too_large() -> None:
    data = files.text_pdf()

    checked = await check_upload(upload(data), allowed=RESUME_KINDS, max_bytes=len(data))
    with pytest.raises(FileTooLarge) as refused:
        await check_upload(upload(data), allowed=RESUME_KINDS, max_bytes=len(data) - 1)

    assert checked.data == data
    assert (
        refused.value.detail
        == f"The file is larger than {len(data) - 1:,} bytes, the most it may be."
    )


async def test_the_cap_is_named_in_mebibytes_when_it_is_whole_ones() -> None:
    with pytest.raises(FileTooLarge) as refused:
        await check(bytes(5 * 1024 * 1024 + 1), cap=5 * 1024 * 1024)

    assert refused.value.slug == "file-too-large"
    assert "5 MiB" in refused.value.detail


async def test_an_empty_file_is_refused() -> None:
    with pytest.raises(EmptyFile) as refused:
        await check(b"")

    assert refused.value.slug == "empty-file"


@pytest.mark.parametrize(
    "data",
    [
        files.html_page(),
        files.elf_executable(),
        files.macro_docx(),
        files.plain_zip(),
        files.ole_document(),
        files.zip_bomb_docx(),
        b"\x89PNG\r\n\x1a\n" + bytes(8),
    ],
    ids=["html", "elf", "docm", "zip", "ole", "zip-bomb", "png"],
)
async def test_other_kinds_are_unsupported_and_the_answer_names_the_accepted_ones(
    data: bytes,
) -> None:
    with pytest.raises(UnsupportedFileType) as refused:
        await check(data, "resume.pdf")

    assert refused.value.slug == "unsupported-file-type"
    assert refused.value.detail.startswith("Upload a PDF or DOCX file.")


@pytest.mark.parametrize(
    ("name", "kind", "cleaned"),
    [
        ("resume.pdf", FileKind.PDF, "resume.pdf"),
        ("C:\\Users\\asha\\Resume Final.PDF", FileKind.PDF, "Resume Final.pdf"),
        ("../../etc/passwd", FileKind.DOCX, "passwd.docx"),
        ("cv.docx", FileKind.PDF, "cv.pdf"),
        ("cv", FileKind.DOCX, "cv.docx"),
        ("my.cv.2026.final.docx", FileKind.DOCX, "my.cv.2026.final.docx"),
        ('"quoted" name\'s.pdf', FileKind.PDF, "quoted names.pdf"),
        ("  spaced   out\tname .pdf", FileKind.PDF, "spaced out name.pdf"),
        ("bell\x07and\x00nul.pdf", FileKind.PDF, "bellandnul.pdf"),
        ("invoice\u202egnp.exe", FileKind.PDF, "invoicegnp.pdf"),
        ("e\u0301te.docx", FileKind.DOCX, "\u00e9te.docx"),
        (".pdf", FileKind.PDF, "resume.pdf"),
        ("...", FileKind.DOCX, "resume.docx"),
        ("", FileKind.PDF, "resume.pdf"),
        (None, FileKind.DOCX, "resume.docx"),
        ("notes", FileKind.MARKDOWN, "notes.md"),
        ("\\", FileKind.PNG, "file.png"),
    ],
)
def test_names_are_cleaned(name: str | None, kind: FileKind, cleaned: str) -> None:
    assert clean_filename(name, kind) == cleaned


@pytest.mark.parametrize(
    ("name", "kind", "cleaned"),
    [
        ("", FileKind.PDF, "policy.pdf"),
        (None, FileKind.DOCX, "policy.docx"),
        ("...", FileKind.MARKDOWN, "policy.md"),
        ("\\", FileKind.TEXT, "policy.txt"),
        ("Leave policy.md", FileKind.MARKDOWN, "Leave policy.md"),
    ],
)
def test_a_route_names_the_stem_of_a_name_with_nothing_usable_left(
    name: str | None, kind: FileKind, cleaned: str
) -> None:
    assert clean_filename(name, kind, default_stem="policy") == cleaned


async def test_the_check_gives_a_nameless_upload_the_routes_stem_or_the_kinds() -> None:
    data = files.text_pdf()

    policy = await check_upload(
        upload(data, ".pdf"), allowed=RESUME_KINDS, max_bytes=CAP, default_stem="policy"
    )
    resume = await check_upload(upload(data, ".pdf"), allowed=RESUME_KINDS, max_bytes=CAP)

    assert (policy.filename, resume.filename) == ("policy.pdf", "resume.pdf")


def test_a_long_name_is_cut_to_120_characters_keeping_its_extension() -> None:
    cleaned = clean_filename("a" * 300 + ".docx", FileKind.DOCX)

    assert cleaned == "a" * (FILENAME_MAX - len(".docx")) + ".docx"


@given(st.text(max_size=400), st.sampled_from(list(FileKind)))
def test_a_cleaned_name_is_short_safe_and_ends_in_its_kinds_extension(
    name: str, kind: FileKind
) -> None:
    cleaned = clean_filename(name, kind)

    assert 1 <= len(cleaned) <= FILENAME_MAX
    assert cleaned == unicodedata.normalize("NFC", cleaned)
    assert cleaned.endswith((".pdf", ".docx", ".png", ".jpg", ".md", ".txt"))
    assert cleaned == clean_filename(cleaned, kind)
    assert not set(cleaned) & set("\"'/\\")
    assert all(unicodedata.category(character) not in {"Cc", "Cf", "Cs"} for character in cleaned)
    assert cleaned == cleaned.strip()
    assert "  " not in cleaned


def test_sizes_are_named_for_people() -> None:
    assert size_label(5 * 1024 * 1024) == "5 MiB"
    assert size_label(1500) == "1,500 bytes"


def test_the_unsupported_answer_names_the_kinds_in_order() -> None:
    assert unsupported_detail(frozenset({FileKind.PNG})).startswith("Upload a PNG file.")
    assert unsupported_detail(frozenset({FileKind.JPEG, FileKind.PNG, FileKind.PDF})).startswith(
        "Upload a PDF, PNG or JPEG file."
    )
    assert "macros or a password" in unsupported_detail(RESUME_KINDS)
    assert "macros" not in unsupported_detail(frozenset({FileKind.PDF}))
